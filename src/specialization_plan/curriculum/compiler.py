"""Compile a synthetic curriculum into the existing specialization dataset contract."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, verify

from ..dataset import compile_dataset, dataset_record
from ..manifests import items_digest
from ..split import alike, invalidated, sketch
from ..study import assignment_digest
from .catalogue import PUBLIC_PRACTICE_MARKER, STAGES, TOPICS, classify, exercise, pin, verify_checks

TASK = "specialization.curriculum_task"
SCREEN = "specialization.curriculum_screen"
CARD = "specialization.curriculum_card"
PARTS = ("train", "validation", "test")
MAX_TASKS = 256
MAX_PUBLIC = 256
FAMILY_CAP = 4


@dataclass(frozen=True)
class SourceRight:
    """A synthetic fixture of externally resolved, current rights for exact source and task bytes."""

    source: str
    revision: str
    artifact: str
    task: str
    principal: str
    operation: str
    decision: str
    expires_at: str
    policy_epoch: int


@dataclass(frozen=True)
class CompiledCurriculum:
    card: Record
    dataset: Record
    split: dict[str, Any]
    items: list[dict[str, Any]]
    examples: dict[str, dict[str, Any]]
    exposed: tuple[tuple[str, ...], ...]
    exposed_digests: tuple[str, ...]


def digest(record: Record) -> str:
    return record["envelope"]["digest"]


def _synthetic(record: Record, kind: str) -> None:
    env = verify(record)["envelope"]
    if (env["kind"], env["purpose"], env["decision"]["outcome"]) != (kind, "synthetic_test", "NO_DECISION"):
        raise ContractError("curriculum_synthetic_only")


def _exposure(public_prompts: Sequence[str]) -> tuple[tuple[tuple[str, ...], ...], tuple[str, ...]]:
    if len(public_prompts) > MAX_PUBLIC:
        raise ContractError("curriculum_exposure_too_large")
    if any(type(prompt) is not str or not 1 <= len(prompt) <= 4096 for prompt in public_prompts):
        raise ContractError("curriculum_exposure_invalid")
    return (tuple(sorted({tuple(sketch(prompt)) for prompt in public_prompts})),
            tuple(sorted({pin(prompt) for prompt in public_prompts})))


def _screen(screen: Record, *, expected: str, candidate: str, public: str, inventory: str, epoch: int, now: str) -> None:
    _synthetic(screen, SCREEN)
    body = screen["payload"]
    if (digest(screen), body["candidate"], body["public"], body["inventory"], screen["envelope"]["policy_epoch"]) != (
        expected, candidate, public, inventory, epoch
    ):
        raise ContractError("curriculum_screen_mismatch")
    if not parse_time(screen["envelope"]["created_at"]) <= parse_time(now) < parse_time(body["expires_at"]):
        raise ContractError("curriculum_screen_stale")
    if body["result"] != "clear":
        raise ContractError("curriculum_benchmark_overlap" if body["result"] == "overlap" else "curriculum_benchmark_unknown")


def _rights(row: Record, given: SourceRight | None, *, principal: str, epoch: int, until: str) -> SourceRight:
    source = row["payload"]["source"]
    if not isinstance(given, SourceRight) or (
        given.source, given.revision, given.artifact, given.task, given.principal, given.operation, given.policy_epoch
    ) != (source["id"], source["revision"], source["artifact"], digest(row), principal, "fine_tuning", epoch):
        raise ContractError("training_rights_unavailable")
    if parse_time(given.expires_at) <= parse_time(until):
        raise ContractError("training_rights_unavailable")
    return given


def _coverage(parts: Mapping[str, list[str]], profiles: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    summary = {}
    for part in PARTS:
        one = [profiles[name] for name in parts[part]]
        domains = Counter(row["classification"]["domain"] for row in one)
        stages = Counter(row["classification"]["stage"] for row in one)
        topics = Counter(topic for row in one for topic in row["classification"]["topics"])
        retained = sum(row["retention"] for row in one)
        if not one or not retained:
            raise ContractError("curriculum_partition_coverage_missing")
        summary[part] = {
            "count": len(one), "mixed": stages["mixed_engineering"], "general_retention": retained,
            "domains": dict(sorted(domains.items())), "stages": dict(sorted(stages.items())),
            "topics": dict(sorted(topics.items())),
            "difficulty": dict(sorted(Counter(row["difficulty"] for row in one).items())),
            "languages": dict(sorted(Counter(row["language"] for row in one).items())),
            "negative": sum(row["negative"] for row in one),
            "sites": sorted({row["site"] for row in one}),
        }
    train = summary["train"]
    if (set(train["topics"]) != TOPICS.keys() or set(train["stages"]) != set(STAGES)
            or train["general_retention"] * 10 < train["count"]
            or max(train["domains"].values()) * 2 > train["count"]):
        raise ContractError("curriculum_balance_invalid")
    return summary


def compile_curriculum(
    name: str, tasks: Sequence[Record], *, rights: Mapping[str, SourceRight], principal: str,
    sites: Mapping[str, str], public_prompts: Sequence[str], screening: Record, expected_screening: str,
    current_inventory: str, preprocessing_code: str, seed: int, cutoff: str, now: str, until: str, policy_epoch: int,
    previous: Record | None = None,
) -> CompiledCurriculum:
    """Admit current synthetic fixtures and project their primary check to the #171 format."""
    if not 60 <= len(tasks) <= MAX_TASKS:
        raise ContractError("curriculum_size_invalid")
    if not 3 <= len(sites) <= MAX_TASKS or set(sites.values()) != set(PARTS):
        raise ContractError("curriculum_site_unknown")
    if not parse_time(cutoff) <= parse_time(now) < parse_time(until):
        raise ContractError("invalid_window")
    for record in tasks:
        _synthetic(record, TASK)
    ordered = sorted(tasks, key=lambda row: row["envelope"]["subject"]["id"])
    candidate = pin([digest(row) for row in ordered])
    exposed, exposed_digests = _exposure(public_prompts)
    public = pin([list(exposed_digests), [list(marks) for marks in exposed]])
    _screen(screening, expected=expected_screening, candidate=candidate, public=public,
            inventory=current_inventory, epoch=policy_epoch, now=now)

    examples, profiles, cards, items = {}, {}, {}, []
    fingerprints, prompts, families, sources = set(), {}, Counter(), {}
    for record in ordered:
        env, row = record["envelope"], record["payload"]
        name_one = env["subject"]["id"]
        if name_one in examples:
            raise ContractError("item_repeated")
        if env["policy_epoch"] > policy_epoch or parse_time(env["created_at"]) > parse_time(now):
            raise ContractError("curriculum_task_stale")
        source = row["source"]
        if sources.setdefault(source["id"], source) != source:
            raise ContractError("source_identity_conflict")
        right = _rights(record, rights.get(name_one), principal=principal, epoch=policy_epoch, until=until)
        label = classify(row["checks"])
        checks = verify_checks(row)
        negative = any(check["answer"] is False for check in row["checks"])
        disposition = "reference_only"
        if label["stage"] == "mixed_engineering":
            disposition = "abstain_in_fixture" if negative else "eligible_in_fixture"
        if row["disposition"] != disposition:
            raise ContractError("curriculum_disposition_mismatch")
        if row["retention"] and (label["stage"] != "foundations" or row["checks"][0]["topic"] not in
                                 {"algorithms", "data_structures", "python", "rust"}):
            raise ContractError("curriculum_retention_invalid")
        if sites.get(row["site"]) not in PARTS:
            raise ContractError("curriculum_site_unknown")
        families[row["family"]] += 1
        if families[row["family"]] > FAMILY_CAP:
            raise ContractError("curriculum_family_cap_exceeded")
        question = row["prompt"]
        if not question.startswith(PUBLIC_PRACTICE_MARKER + " "):
            raise ContractError("curriculum_public_marker_missing")
        marks = sketch(question)
        if len(marks) < 4:
            raise ContractError("curriculum_prompt_too_short")
        if pin(question) in exposed_digests or any(alike(marks, other) for other in exposed):
            raise ContractError("curriculum_benchmark_overlap")
        fingerprint = pin(sorted([check["topic"], check["recipe"], check["inputs"]] for check in row["checks"]))
        if fingerprint in fingerprints or any(alike(marks, other) for other in prompts.values()):
            raise ContractError("curriculum_duplicate")
        fingerprints.add(fingerprint)
        prompts[name_one] = marks

        example = exercise(row["checks"][0], f"{question}\nFixture metadata {digest(record)}")
        example_digest = pin(example)
        examples[name_one] = example
        profiles[name_one] = {"family": row["family"], "task": label["task"], "source_artifact": source["artifact"],
                              "rights_decision": right.decision}
        cards[name_one] = {"item": name_one, "record": digest(record), "site": row["site"], "classification": label,
                           "checks": checks, "difficulty": row["difficulty"], "language": row["language"],
                           "retention": row["retention"], "negative": negative, "disposition": disposition}
        items.append({"id": name_one, "domain": label["domain"], "kind": "data", "source": source["id"],
                      "revision": source["revision"], "content_sha256": example_digest,
                      "sketch": sketch(canonical(example).decode("utf-8")), "observed_at": env["created_at"],
                      "derived_from": sorted(row["derived_from"]), "disclosure": "complete",
                      "rights": {"operation": "fine_tuning", "artifact_digest": example_digest, "expires_at": right.expires_at},
                      "reviewer": "synthetic:curriculum-reference", "exposed": False, "withdrawn": False})

    if sum(row["classification"]["stage"] == "mixed_engineering" for row in cards.values()) < 20:
        raise ContractError("curriculum_mixed_coverage_missing")
    config = pin({"catalogue_version": "1.0.0", "candidate": candidate, "screen": digest(screening),
                  "sites": dict(sites), "principal": principal, "seed": seed, "part_minimums": [60, 20], "family_cap": FAMILY_CAP})
    if previous is not None:
        _synthetic(previous, "specialization.dataset")
    withdrawals = previous["payload"]["withdrawals"] if previous is not None else []
    dataset = dataset_record(name, items, profiles=profiles, examples=examples, preprocessing_code=preprocessing_code,
                             preprocessing_config=config, at=now, policy_epoch=policy_epoch, previous=previous,
                             withdrawals=withdrawals)
    split = compile_dataset(dataset, items, expected_dataset=digest(dataset), current_dataset=digest(dataset),
                            cutoff=cutoff, now=now, until=until, seed=seed, exposed=exposed, exposed_digests=exposed_digests)
    if split["excluded"] or sum(len(split[part]) for part in PARTS) != len(tasks):
        raise ContractError("curriculum_split_exclusions")
    if any(sites[cards[item]["site"]] != part for part in PARTS for item in split[part]):
        raise ContractError("curriculum_site_overlap")
    coverage = _coverage(split, cards)
    train_weights = {domain: max(1, coverage["train"]["count"] // count)
                     for domain, count in coverage["train"]["domains"].items()}
    card = seal(
        kind=CARD, subject_id=name, purpose="synthetic_test", actor={"id": "producer:curriculum", "role": "producer"},
        policy_epoch=policy_epoch, created_at=now,
        inputs=[reference("dataset", dataset), reference("screening", screening)], outcome="NO_DECISION",
        reasons=["public_synthetic_practice"], invalidated_by=["rights_changed", "source_withdrawn", "exposure_changed"],
        payload={"schema_version": "1.0.0", "synthetic": True, "purpose": "public_synthetic_practice",
                 "candidate": candidate, "dataset": digest(dataset), "split": assignment_digest(split), "public": public,
                 "coverage": coverage, "proposed_domain_weights": train_weights, "records": list(cards.values()),
                 "training_authorization": "NOT_OBTAINED", "independent_acceptance": "NOT_OBTAINED"},
    )
    return CompiledCurriculum(card, dataset, split, items, examples, exposed, exposed_digests)


def record_withdrawal(compiled: CompiledCurriculum, *, source: str, at: str, decision: str,
                      policy_epoch: int, adapters: Mapping[str, Mapping[str, Any]]) -> tuple[Record, dict[str, Any]]:
    """Tombstone one exact source and report invalidated descendants and proposed adapters."""
    _synthetic(compiled.card, CARD)
    _synthetic(compiled.dataset, "specialization.dataset")
    env, data = compiled.dataset["envelope"], compiled.dataset["payload"]
    if (digest(compiled.dataset) != compiled.card["payload"]["dataset"]
            or items_digest(compiled.items) != data["lineage"]["items_sha256"]):
        raise ContractError("dataset_snapshot_changed")
    if policy_epoch <= env["policy_epoch"]:
        raise ContractError("curriculum_task_stale")
    roots = [row["id"] for row in compiled.items if row["source"] == source]
    if not roots:
        raise ContractError("unknown_item")
    profiles = {row["item"]: {key: row[key] for key in ("family", "task", "source_artifact", "rights_decision")}
                for row in data["profiles"]}
    revised = dataset_record(env["subject"]["id"], compiled.items, profiles=profiles, examples=compiled.examples,
                             preprocessing_code=data["preprocessing_code"], preprocessing_config=data["preprocessing_config"],
                             at=at, policy_epoch=policy_epoch, previous=compiled.dataset,
                             withdrawals=[*data["withdrawals"], {"source": source, "at": at, "decision": decision}])
    tombstones = revised["payload"]["withdrawn_inputs"]
    affected = [row["id"] for row in compiled.items if row["content_sha256"] in tombstones["content"]
                or profiles[row["id"]]["source_artifact"] in tombstones["artifacts"]]
    return revised, invalidated(affected, compiled.items, adapters)
