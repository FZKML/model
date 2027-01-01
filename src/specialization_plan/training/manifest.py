"""Plan one synthetic specialization run from existing preregistered inputs."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256, verify

from ..protocol import protocol_record
from ..split import Item

RUN = "specialization.training_run"
METHODS = frozenset({"sft", "lora", "qlora"})
GENERAL = "evidence_grounded_engineering"
CHARGES = ("tokens", "device_seconds", "memory_bytes", "storage_bytes", "cost_micros")


@dataclass(frozen=True)
class StudyInputs:
    protocol: Record
    dataset: Record
    split: Mapping[str, Any]
    study: Mapping[str, Any]
    items: Sequence[Item]
    exposed: Sequence[Sequence[str]] = ()
    exposed_digests: Sequence[str] = ()


def digest(record: Record) -> str:
    return record["envelope"]["digest"]


def pin(value: Any) -> str:
    return sha256(canonical(value))


def synthetic(record: Record, kind: str) -> None:
    verify(record)
    envelope = record["envelope"]
    if (envelope["kind"] != kind or envelope["purpose"] != "synthetic_test"
            or envelope["decision"]["outcome"] != "NO_DECISION" or not record["payload"]["synthetic"]):
        raise ContractError("training_synthetic_only")


def _protocol(inputs: StudyInputs, at: str) -> None:
    synthetic(inputs.protocol, "specialization.protocol")
    synthetic(inputs.dataset, "specialization.dataset")
    env, body = inputs.protocol["envelope"], inputs.protocol["payload"]
    if not parse_time(env["created_at"]) <= parse_time(at) < parse_time(body["until"]):
        raise ContractError("training_outside_window")
    expected = protocol_record(
        env["subject"]["id"], dataset=inputs.dataset, current_dataset=digest(inputs.dataset), items=inputs.items,
        split=inputs.split, study=inputs.study, design=body["design"], at=env["created_at"],
        exposed=inputs.exposed, exposed_digests=inputs.exposed_digests,
    )
    if digest(expected) != digest(inputs.protocol):
        raise ContractError("training_protocol_mismatch")


def _roster(inputs: StudyInputs) -> tuple[list[dict], list[dict]]:
    """Project training cases and their transitive rights pins without copying examples."""
    body = inputs.dataset["payload"]
    items = {row["id"]: row for row in body["lineage"]["items"]}
    profiles = {row["item"]: row for row in body["profiles"]}
    train = set(inputs.split["train"])
    protected = set(inputs.split["validation"]) | set(inputs.split["test"])
    roster, lineage = [], set(train)
    pending = list(train)
    while pending:
        name = pending.pop()
        ancestors = set(items[name]["derived_from"])
        if not ancestors <= train or ancestors & protected:
            raise ContractError("training_held_ancestor")
        pending.extend(ancestors - lineage)
        lineage.update(ancestors)
    for name in sorted(train):
        profile, row = profiles[name], items[name]
        if (row["disclosure"] != "complete" or row["reviewer"] is None or row["exposed"] or row["withdrawn"]
                or not profile["quality"]["passed"] or row["rights"] is None
                or row["rights"]["operation"] != "fine_tuning"):
            raise ContractError("training_case_unavailable")
        roster.append({"item": name, "family": profile["family"], "task": profile["task"],
                       "content": row["content_sha256"]})
    rights = [{"item": name, "source": items[name]["source"], "revision": items[name]["revision"],
               "artifact": profiles[name]["source_artifact"], "content": items[name]["content_sha256"],
               "decision": profiles[name]["rights_decision"], "expires_at": items[name]["rights"]["expires_at"]}
              for name in sorted(lineage)]
    return roster, rights


def schedule(roster: list[dict], phases: list[dict], seed: int, batch_size: int) -> list[list[str]]:
    """Cycle over families first so a family with many copies gains no sampling weight."""
    families: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in roster:
        families[row["task"]][row["family"]].append(row["item"])
    queues = {
        task: [[*sorted(group_rows, key=lambda item: pin([seed, item]))]
               for family, group_rows in sorted(groups.items(), key=lambda entry: (pin([seed, entry[0]]), entry[0]))]
        for task, groups in families.items()
    }
    cursor: dict[str, int] = dict.fromkeys(queues, 0)
    result = []
    for phase in phases:
        weights = phase["weights"]
        by_task = {row["task"]: row["weight"] for row in weights}
        if (len(by_task) != len(weights) or GENERAL not in by_task or set(by_task) != set(queues)):
            raise ContractError("training_curriculum_coverage")
        # Spread the weighted tickets across the phase, including small phases.
        tickets = sorted((pin([seed, len(result), task, turn]), task)
                         for task, weight in by_task.items() for turn in range(weight))
        sequence = [task for _, task in tickets]
        for step in range(phase["steps"]):
            batch = []
            for slot in range(batch_size):
                task = GENERAL if step == 0 and slot == 0 else sequence[(step * batch_size + slot) % len(sequence)]
                groups = queues[task]
                seen = cursor[task]
                group = groups[seen % len(groups)]
                batch.append(group[(seen // len(groups)) % len(group)])
                cursor[task] += 1
            result.append(batch)
    return result


def run_record(
    name: str, inputs: StudyInputs, *, candidate: str, seed: int, config: dict, phases: list[dict],
    toolchain: dict, budget: dict, script: str, at: str, federated: dict | None = None,
) -> Record:
    """Bind the frozen model, schedule, training method, rights, and compute envelope."""
    _protocol(inputs, at)
    study = inputs.protocol["payload"]
    design = study["design"]
    arm = next((row for row in design["candidates"] if row["id"] == candidate), None)
    if arm is None or arm["method"] not in METHODS:
        raise ContractError("training_method_unavailable")
    if seed not in design["seeds"]:
        raise ContractError("training_unplanned_seed")
    roster, rights = _roster(inputs)
    body = {
        "schema_version": "1.0.0", "synthetic": True, "training_authorization": "NOT_OBTAINED",
        "independent_acceptance": "NOT_OBTAINED", "protocol": digest(inputs.protocol), "dataset": digest(inputs.dataset),
        "split": study["split"], "until": study["until"], "candidate": deepcopy(arm), "seed": seed,
        "base": design["pins"]["base"], "tokenizer": design["pins"]["tokenizer"], "template": design["pins"]["template"],
        "runtime": design["pins"]["runtime"], "evaluation_protocol": design["pins"]["evaluation_protocol"],
        "exposure_snapshot": design["pins"]["exposure_snapshot"], "baseline": inputs.study["frozen_baseline"],
        "config": deepcopy(config), "phases": deepcopy(phases), "toolchain": deepcopy(toolchain),
        "budget": deepcopy(budget), "script": script, "rights_snapshot": pin(rights),
        "train_roster": pin(roster), "schedule": pin([]), "federated": deepcopy(federated),
    }
    options = dict(kind=RUN, subject_id=name, purpose="synthetic_test",
                   actor={"id": "producer:scripted_training", "role": "producer"},
                   policy_epoch=inputs.protocol["envelope"]["policy_epoch"], created_at=at,
                   outcome="NO_DECISION", reasons=["synthetic_only", "training_authorization_not_obtained"],
                   inputs=[reference("protocol", inputs.protocol), reference("dataset", inputs.dataset)],
                   invalidated_by=["rights_changed", "source_withdrawn", "dataset_superseded", "base_changed", "budget_changed"])
    # The closed schema checks every option before the sampler or budget maths uses it.
    seal(payload=body, **options)
    if (pin(config) != arm["training_config"] or arm["optimizer"] != {
        "name": config["optimizer"]["name"], "configuration": pin(config["optimizer"]),
    }):
        raise ContractError("training_configuration_mismatch")
    if config["optimizer"]["warmup_steps"] >= budget["steps"] or config["batch_size"] * config["sequence_tokens"] > budget["tokens"]:
        raise ContractError("training_configuration_mismatch")
    if (
        any(budget[key] > arm["budget"][key] for key in ("steps", "tokens", "memory_bytes", "device_seconds"))
        or any(budget[key] > inputs.study["budget"][key] for key in ("storage_bytes", "cost_micros"))
        or sum(phase["steps"] for phase in phases) != budget["steps"]
    ):
        raise ContractError("training_budget_exceeded")
    if federated is not None:
        sites = federated["sites"]
        if (arm["method"] == "sft" or federated["target"] not in arm["target_modules"]
                or len({site["site"] for site in sites}) != len(sites) or federated["minimum_sites"] > len(sites)
                or len({site["train"] for site in sites}) != len(sites)
                or {site["train"] for site in sites} & {site["holdout"] for site in sites}
                or any(site["rank_cap"] > arm["rank"] for site in sites)):
            raise ContractError("training_federated_scope")
    body["schedule"] = pin(schedule(roster, phases, seed, config["batch_size"]))
    return seal(payload=body, **options)


def rebuild(record: Record, inputs: StudyInputs) -> tuple[list[list[str]], list[dict]]:
    synthetic(record, RUN)
    env, body = record["envelope"], record["payload"]
    checked = run_record(
        env["subject"]["id"], inputs, candidate=body["candidate"]["id"], seed=body["seed"], config=body["config"],
        phases=body["phases"], toolchain=body["toolchain"], budget=body["budget"], script=body["script"],
        at=env["created_at"], federated=body["federated"],
    )
    if digest(checked) != digest(record):
        raise ContractError("training_manifest_mismatch")
    roster, rights = _roster(inputs)
    return schedule(roster, body["phases"], body["seed"], body["config"]["batch_size"]), rights
