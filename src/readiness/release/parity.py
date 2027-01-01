"""Score matched synthetic runtime observations and rehearse a fail-closed rollback."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from fractions import Fraction
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal
from scorecard.score import percentile

from .release import MANIFEST, check_package, digest, fallback_eligible, synthetic

PROTOCOL = "model_release.protocol"
OBSERVATION = "model_release.observation"
REPORT = "model_release.rehearsal"
DOMAINS = ("aggregation", "cryptography", "defensive_security", "encryption", "engineering", "federation", "zero_knowledge")
PHASES = ("cold", "warm")


def protocol(payload: dict, *, created_at: str, policy_epoch: int) -> Record:
    record = seal(kind=PROTOCOL, subject_id="synthetic:release:protocol", purpose="synthetic_test", payload=deepcopy(payload),
                  actor={"id": "synthetic:evaluator", "role": "producer"}, created_at=created_at,
                  policy_epoch=policy_epoch, outcome="NO_DECISION", reasons=["unapproved_rehearsal"])
    _roster(record["payload"])
    return record


def _roster(rules: dict) -> dict[str, dict]:
    tasks = {task["id"]: task for task in rules["tasks"]}
    if rules["settings"]["max_output_tokens"] >= rules["settings"]["context_tokens"]:
        raise ContractError("release_context_budget")
    if len(tasks) != len(rules["tasks"]):
        raise ContractError("release_duplicate_task")
    for domain in DOMAINS:
        independent = {row["family"] for row in tasks.values() if row["domain"] == domain}
        if len(independent) < rules["domains"][domain]["min_families"]:
            raise ContractError("release_domain_coverage")
    return tasks


def observe(release: Record, plan: Record, *, host: dict, rows: list[dict],
            created_at: str, policy_epoch: int) -> Record:
    """Bind staged measurements to one exact synthetic release and protocol."""
    synthetic(release, MANIFEST)
    synthetic(plan, PROTOCOL)
    return seal(kind=OBSERVATION, subject_id=release["envelope"]["subject"]["id"], purpose="synthetic_test",
                payload={"schema_version": "1.0.0", "basis": "synthetic", "release": digest(release),
                         "protocol": digest(plan), "settings": deepcopy(plan["payload"]["settings"]),
                         "host": deepcopy(host), "rows": deepcopy(rows)},
                actor={"id": "synthetic:evaluator", "role": "producer"}, created_at=created_at, policy_epoch=policy_epoch,
                outcome="NO_DECISION", reasons=["synthetic_observation"],
                inputs=[reference("release", release), reference("protocol", plan)])


def _rows(record: Record, release: Record, plan: Record, tasks: Mapping[str, dict], now: str, epoch: int,
          revoked: frozenset[str]) -> dict[tuple[str, str], dict]:
    synthetic(record, OBSERVATION)
    body, envelope = record["payload"], record["envelope"]
    if (body["release"] != digest(release) or body["protocol"] != digest(plan)
            or body["settings"] != plan["payload"]["settings"]
            or body["host"]["device"] != release["payload"]["runtime"]["device"]
            or {item["role"]: item["digest"] for item in envelope["inputs"]} != {"release": digest(release), "protocol": digest(plan)}
            or len(envelope["inputs"]) != 2):
        raise ContractError("release_observation_mismatch")
    if (envelope["policy_epoch"] != epoch or not max(plan["envelope"]["created_at"], release["envelope"]["created_at"])
            <= envelope["created_at"] <= now):
        raise ContractError("release_observation_stale")
    host = body["host"]
    if not host["measured_at"] <= envelope["created_at"] <= now < host["expires_at"]:
        raise ContractError("release_host_stale")
    if digest(record) in revoked or body["host"]["identity"] in revoked:
        raise ContractError("release_observation_revoked")
    rows = {(row["task"], row["phase"]): row for row in body["rows"]}
    if len(rows) != len(body["rows"]) or rows.keys() != {(task, phase) for task in tasks for phase in PHASES}:
        raise ContractError("release_unmatched_tasks")
    return rows


def _checks(release: Record, host: dict, rows: Mapping, baseline: Mapping | None, rules: dict,
            tasks: Mapping[str, dict]) -> tuple[set[str], set[str], dict]:
    failures, unknown = set(), set()
    budget, settings = rules["budget"], rules["settings"]
    rates = {domain: [0, 0] for domain in DOMAINS}
    size = release["payload"]["build_parts"]["weight_bytes"]
    latency = {phase: [] for phase in PHASES}
    throughput: dict[str, list[int]] = {phase: [] for phase in PHASES}
    peak_ram = peak_gpu = cost = verified = 0

    if host["identity"] is None or host["ram_bytes"] is None or host["accelerator_bytes"] is None:
        unknown.add("host_unassessed")
    if host["device"] == "cpu" and (host["accelerator_bytes"] not in (0, None) or host["shared_bytes"] is not None):
        failures.add("host_device_mismatch")
    if settings["context_tokens"] > release["payload"]["runtime"]["context_tokens"]:
        failures.add("runtime_context_overflow")

    for key, row in rows.items():
        name, phase = key
        task = tasks[name]
        ram, gpu, elapsed = row["peak_ram_bytes"], row["peak_accelerator_bytes"], row["elapsed_ms"]
        if row["prompt"] != task["prompt"]:
            failures.add("prompt_mismatch")
        if not row["shape_valid"] or row["tool_schema"] != rules["tool_schema"] or row["tool_result"] != task["tool_result"]:
            failures.add("tool_contract_mismatch")
        if row["numeric_result"] != task["numeric_result"]:
            failures.add("numeric_parity_mismatch")
        if (row["input_tokens"] + settings["max_output_tokens"] > settings["context_tokens"]
                or row["output_tokens"] > settings["max_output_tokens"]):
            failures.add("context_overflow")
        if baseline is not None and any(row[field] != baseline[key][field] for field in ("token_sequence", "rendered_prompt", "input_tokens")):
            failures.add("tokenization_parity_mismatch")
        if row["critical_failures"]:
            failures.add("critical_failure")
        if row["grade"] == "ungraded":
            unknown.add("quality_unassessed")
        correct = row["grade"] == "verified"
        verified += correct
        counts = rates[task["domain"]]
        counts[0] += correct
        counts[1] += 1
        if ram is None or gpu is None:
            unknown.add("memory_unassessed")
        else:
            if (ram > budget["ram_bytes"] or gpu > budget["accelerator_bytes"]
                    or (host["ram_bytes"] is not None and ram > host["ram_bytes"])
                    or (host["accelerator_bytes"] is not None and gpu > host["accelerator_bytes"])
                    or (host["shared_bytes"] is not None and ram + gpu > host["shared_bytes"])):
                failures.add("memory_overflow")
            if ram + gpu < size or (host["device"] == "cpu" and gpu != 0):
                failures.add("memory_inconsistent")
            peak_ram, peak_gpu = max(peak_ram, ram), max(peak_gpu, gpu)
        if elapsed is None or row["cost_micros"] is None:
            unknown.add("resources_unassessed")
        if elapsed is not None:
            if elapsed > budget["deadline_ms"]:
                failures.add("deadline_exceeded")
            latency[phase].append(elapsed)
            if elapsed > 0:
                throughput[phase].append(row["output_tokens"] * 1000 // elapsed)
        if row["cost_micros"] is not None:
            cost += row["cost_micros"]

    for domain, (met, total) in rates.items():
        floor = rules["domains"][domain]["floor_bp"]
        if met * 10_000 < floor * total:
            # Unknown grades stay distinct from a demonstrated quality failure.
            ungraded = sum(row["grade"] == "ungraded" and tasks[key[0]]["domain"] == domain for key, row in rows.items())
            if (met + ungraded) * 10_000 < floor * total:
                failures.add(f"{domain}_quality_below_floor")
    if cost > budget["cost_micros"]:
        failures.add("cost_exceeded")
    priced = all(row["cost_micros"] is not None for row in rows.values())
    return failures, unknown, {
        "weight_bytes": size, "peak_ram_bytes": peak_ram if "memory_unassessed" not in unknown else None,
        "peak_accelerator_bytes": peak_gpu if "memory_unassessed" not in unknown else None,
        "cold_p95_ms": percentile(latency["cold"], 95), "warm_p95_ms": percentile(latency["warm"], 95),
        "cold_p50_tokens_per_second": percentile(throughput["cold"], 50),
        "warm_p50_tokens_per_second": percentile(throughput["warm"], 50),
        "cost_micros": cost if priced else None,
        "cost_per_verified_micros": -(-cost // verified) if priced and verified else None,
        "verified": verified, "tasks": len(rows),
        "domains": {domain: {"met": count, "of": total} for domain, (count, total) in rates.items()},
    }


def _verdict(release: str, failures: set[str], unknown: set[str], stats: dict | None) -> dict:
    return {"release": release, "state": "blocked" if failures else "unassessed" if unknown else "eligible",
            "reasons": sorted(failures | unknown), "metrics": stats}


def _key(row: dict) -> tuple:
    metrics = row["metrics"]
    return (metrics["weight_bytes"], metrics["peak_ram_bytes"] + metrics["peak_accelerator_bytes"],
            metrics["warm_p95_ms"], Fraction(metrics["cost_micros"], max(metrics["verified"], 1)), row["release"])


def rehearse(
    plan: Record, baseline: Record, releases: Sequence[Record], observations: Sequence[Record],
    evidence: Mapping[str, Record], *, now: str, policy_epoch: int, revoked: frozenset[str] = frozenset(),
    current: str | None = None,
) -> Record:
    """Compare one matched host cell. A selected release can only be simulated."""
    parse_time(now)
    synthetic(plan, PROTOCOL)
    if plan["envelope"]["policy_epoch"] != policy_epoch or plan["envelope"]["created_at"] > now or digest(plan) in revoked:
        raise ContractError("release_protocol_stale")
    if not 1 <= len(releases) <= 16 or len(observations) > len(releases):
        raise ContractError("release_invalid_cell")
    packages = {}
    for item in releases:
        synthetic(item, MANIFEST)
        packages[digest(item)] = item
    base = digest(baseline)
    synthetic(baseline, MANIFEST)
    if len(packages) != len(releases) or base not in packages or (current is not None and current not in packages):
        raise ContractError("release_invalid_cell")
    pins = dict(evidence) | packages
    observed = {}
    for item in observations:
        synthetic(item, OBSERVATION)
        key = item["payload"]["release"]
        if key in observed or key not in packages:
            raise ContractError("release_invalid_cell")
        observed[key] = item

    rules = plan["payload"]
    tasks = _roster(rules)
    base_rows, host = None, None
    statuses = {}
    bound_fallbacks = {}
    for key in [base, *sorted(packages.keys() - {base})]:
        release, observation = packages[key], observed.get(key)
        try:
            check_package(release, pins, now, policy_epoch, revoked)
        except ContractError as error:
            if error.code in ("release_revoked", "release_expired", "release_stale_policy", "release_adapter_expired"):
                bound_fallbacks[key] = release["payload"]["fallback"]
            statuses[key] = _verdict(key, {error.code}, set(), None)
            continue
        bound_fallbacks[key] = release["payload"]["fallback"]
        if observation is None:
            statuses[key] = _verdict(key, set(), {"observation_missing"}, None)
            continue
        try:
            rows = _rows(observation, release, plan, tasks, now, policy_epoch, revoked)
        except ContractError as error:
            statuses[key] = _verdict(key, {error.code}, set(), None)
            continue
        current_host = observation["payload"]["host"]
        if key == base:
            host, base_rows = current_host, rows
        failures, unknown, stats = _checks(release, current_host, rows, base_rows if key != base else None, rules, tasks)
        if key != base:
            if host is None or current_host["identity"] is None or host["identity"] is None:
                unknown.add("host_unassessed")
            elif current_host != host:
                failures.add("host_mismatch")
            if any(release["payload"][field] != baseline["payload"][field]
                   for field in ("base", "adapter", "source_precision", "precision_evidence")):
                failures.add("checkpoint_lineage_mismatch")
            base_status = statuses[base]
            if base_status["state"] != "eligible":
                unknown.add("baseline_unassessed")
            else:
                for domain, result in stats["domains"].items():
                    before = base_status["metrics"]["domains"][domain]
                    allowed = rules["domains"][domain]["max_loss_bp"]
                    if (before["met"] - result["met"]) * 10_000 > allowed * result["of"]:
                        if all(row["grade"] != "ungraded" for pair, row in rows.items() if tasks[pair[0]]["domain"] == domain):
                            failures.add(f"{domain}_quality_regressed")
        statuses[key] = _verdict(key, failures, unknown, stats)

    action, selected = "stop_rehearsal", None
    if current is None:
        if eligible := [row for row in statuses.values() if row["state"] == "eligible"]:
            action, selected = "select_rehearsal", min(eligible, key=_key)["release"]
    elif statuses[current]["state"] == "eligible":
        action, selected = "retain_rehearsal", current
    else:
        fallback = bound_fallbacks.get(current)
        if (fallback in statuses and statuses[fallback]["state"] == "eligible"
                and fallback_eligible(packages[current], pins, now, policy_epoch, revoked)):
            action, selected = "rollback_rehearsal", fallback

    return seal(kind=REPORT, subject_id="synthetic:release:rehearsal", purpose="synthetic_test",
                payload={"schema_version": "1.0.0", "basis": "synthetic", "authority": "NONE",
                         "independent_acceptance": "NOT_OBTAINED", "protocol": digest(plan), "baseline": base,
                         "current": current, "selected": selected, "action": action,
                         "revoked": sorted(revoked), "candidates": [statuses[key] for key in sorted(statuses)]},
                created_at=now, policy_epoch=policy_epoch, actor={"id": "synthetic:packager", "role": "producer"},
                outcome="NO_DECISION", reasons=["rehearsal_only", "acceptance_not_obtained"],
                inputs=[reference("protocol", plan), *(reference("release", item) for item in releases),
                        *(reference("observation", item) for item in observations)])
