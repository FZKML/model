"""Synthetic dataset snapshots, quality checks and family-disjoint assignments."""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, seal, sha256, verify

from .manifests import items_digest, lineage
from .split import Item, compile_split, sketch


# Policy defaults for proposals. Approval and custody remain external decisions.
STRATEGY = {
    "cryptography_explanations": "retrieval_and_established_verification",
    "federated_architecture": "retrieval_and_experimental_tools",
    "rust_generation_and_debugging": "prompt_repository_and_compiler",
    "os_and_kernel": "retrieval_and_native_evidence",
    "scientific_claims": "retrieval_and_claim_verification",
    "mathematics": "deterministic_arithmetic",
    "proof_obligations": "specification_and_established_checkers",
    "evidence_grounded_engineering": "retrieval_and_citation_checks",
}


def check_example(example: Mapping[str, Any]) -> dict[str, Any]:
    """Check a closed synthetic exercise against a fixed local oracle."""
    if set(example) != {"synthetic", "recipe", "inputs", "answer", "context"} or example["synthetic"] is not True:
        raise ContractError("invalid_synthetic_example")
    if not isinstance(example["context"], str) or not 1 <= len(example["context"]) <= 4096:
        raise ContractError("invalid_synthetic_example")
    recipe, inputs = example["recipe"], example["inputs"]
    if type(inputs) is not list or len(inputs) != 2 or any(type(value) is not int or abs(value) > 10**9 for value in inputs):
        raise ContractError("invalid_synthetic_example")
    if recipe == "add_counts":
        expected = inputs[0] + inputs[1]
    elif recipe == "fits_capacity":
        expected = 0 <= inputs[0] <= inputs[1]
    elif recipe == "same_revision":
        expected = inputs[0] == inputs[1]
    else:
        raise ContractError("unknown_example_recipe")
    answer = example["answer"]
    return {"checker": recipe, "example": sha256(canonical(example)), "passed": type(answer) is type(expected) and answer == expected}


def dataset_record(
    name: str, items: Iterable[Item], *, profiles: Mapping[str, Mapping[str, Any]], examples: Mapping[str, Mapping[str, Any]],
    preprocessing_code: str, preprocessing_config: str, at: str, policy_epoch: int,
    withdrawals: Sequence[Mapping[str, Any]] = (), previous: Record | None = None,
) -> Record:
    """Seal the exact checked input revision. The envelope grants no permission."""
    rows = list(items)
    names = {item["id"] for item in rows}
    if not names or len(names) != len(rows) or profiles.keys() != names or examples.keys() != names:
        raise ContractError("dataset_coverage_mismatch")
    entries = []
    for item in sorted(rows, key=lambda row: row["id"]):
        identifier = item["id"]
        quality = check_example(examples[identifier])
        if quality["example"] != item["content_sha256"]:
            raise ContractError("example_digest_mismatch")
        if sketch(canonical(examples[identifier]).decode("utf-8")) != item["sketch"]:
            raise ContractError("example_sketch_mismatch")
        if not quality["passed"]:
            raise ContractError("incorrect_generated_example")
        if set(profiles[identifier]) != {"family", "task", "source_artifact", "rights_decision"}:
            raise ContractError("invalid_dataset_profile")
        entries.append({"item": identifier, **profiles[identifier], "quality": quality})
    if any(set(entry) != {"source", "at", "decision"} for entry in withdrawals):
        raise ContractError("invalid_withdrawal")
    history = sorted((dict(entry) for entry in withdrawals), key=lambda entry: (entry["at"], entry["source"]))
    if any(parse_time(entry["at"]) > parse_time(at) for entry in history):
        raise ContractError("withdrawal_in_future")
    if len({entry["source"] for entry in history}) != len(history):
        raise ContractError("withdrawal_repeated")
    snapshot = lineage(rows)
    revoked = {"content": set(), "artifacts": set()}
    prior = None
    if previous is not None:
        old = verify(previous)
        envelope = old["envelope"]
        if envelope["kind"] != "specialization.dataset" or envelope["subject"]["id"] != name:
            raise ContractError("dataset_lineage_mismatch")
        if parse_time(at) <= parse_time(envelope["created_at"]) or policy_epoch < envelope["policy_epoch"]:
            raise ContractError("dataset_revision_stale")
        if any(entry not in history for entry in old["payload"]["withdrawals"]):
            raise ContractError("withdrawal_history_changed")
        prior = old["payload"]
        revoked = {kind: set(values) for kind, values in prior["withdrawn_inputs"].items()}
    sources = {entry["source"] for entry in history}
    if prior is not None:
        _withdrawn(prior["lineage"]["items"], prior["profiles"], sources, revoked)
    _withdrawn(snapshot["items"], entries, sources, revoked)
    return seal(
        kind="specialization.dataset", subject_id=name, purpose="synthetic_test",
        actor={"id": "producer:specialization", "role": "producer"}, policy_epoch=policy_epoch, created_at=at,
        previous=previous, outcome="NO_DECISION", reasons=["synthetic_only"],
        invalidated_by=["source_withdrawn", "rights_changed", "dataset_superseded", "preprocessing_changed"],
        payload={"schema_version": "1.0.0", "synthetic": True, "training_authorization": "NOT_OBTAINED",
                 "lineage": snapshot, "profiles": entries, "preprocessing_code": preprocessing_code,
                 "preprocessing_config": preprocessing_config, "deduplication": "family_source_lineage_exact_sketch_v1",
                 "withdrawals": history, "withdrawn_inputs": {kind: sorted(values) for kind, values in revoked.items()}},
    )


def compile_dataset(
    record: Record, items: Iterable[Item], *, expected_dataset: str, current_dataset: str, cutoff: str, now: str, until: str,
    seed: int, exposed: Iterable[Sequence[str]] = (), exposed_digests: Iterable[str] = (),
) -> dict[str, Any]:
    """Compile an exact current snapshot against a pinned public exposure list."""
    verified = verify(record)
    envelope, payload = verified["envelope"], verified["payload"]
    if envelope["kind"] != "specialization.dataset":
        raise ContractError("wrong_dataset_kind")
    if not current_dataset == expected_dataset == envelope["digest"]:
        raise ContractError("dataset_snapshot_changed")
    if parse_time(envelope["created_at"]) > parse_time(now):
        raise ContractError("dataset_revision_stale")
    rows = list(items)
    if items_digest(rows) != payload["lineage"]["items_sha256"] or lineage(rows) != payload["lineage"]:
        raise ContractError("dataset_items_changed")
    by_id = {item["id"]: item for item in rows}
    profiles = {row["item"]: row for row in payload["profiles"]}
    if len(profiles) != len(payload["profiles"]) or profiles.keys() != by_id.keys():
        raise ContractError("dataset_coverage_mismatch")
    withdrawn = {entry["source"] for entry in payload["withdrawals"]}
    blocked = {kind: set(values) for kind, values in payload["withdrawn_inputs"].items()}
    sources, family_tasks = {}, {}
    for item in rows:
        profile = profiles[item["id"]]
        if profile["quality"]["example"] != item["content_sha256"]:
            raise ContractError("example_digest_mismatch")
        rights = item["rights"]
        if (profile["rights_decision"] is None or rights is None or rights["operation"] != "fine_tuning"
                or rights["artifact_digest"] != item["content_sha256"] or parse_time(rights["expires_at"]) <= parse_time(until)):
            raise ContractError("training_rights_unavailable")
        if (item["withdrawn"] or item["source"] in withdrawn or item["content_sha256"] in blocked["content"]
                or profile["source_artifact"] in blocked["artifacts"]):
            raise ContractError("source_withdrawn")
        identity = (item["source"], item["revision"])
        if sources.setdefault(identity, profile["source_artifact"]) != profile["source_artifact"]:
            raise ContractError("source_identity_conflict")
        if family_tasks.setdefault(profile["family"], profile["task"]) != profile["task"]:
            raise ContractError("family_task_conflict")
    _check_acyclic(by_id)
    return compile_split(
        rows, families={key: row["family"] for key, row in profiles.items()},
        source_artifacts={key: row["source_artifact"] for key, row in profiles.items()}, exposed=exposed,
        exposed_digests=exposed_digests, cutoff=cutoff, now=now, until=until, seed=seed,
    )


def _withdrawn(
    items: Iterable[Item], profiles: Iterable[Mapping[str, Any]], sources: set[str], revoked: dict[str, set[str]],
) -> None:
    """Keep tombstones for withdrawn inputs and their derivatives across revisions."""
    provenance = {one["item"]: one["source_artifact"] for one in profiles}
    rows = {one["id"]: one for one in items}
    children: dict[str, list[str]] = {}
    copies: dict[str, list[str]] = {}
    artifacts: dict[str, list[str]] = {}
    for name, row in rows.items():
        copies.setdefault(row["content_sha256"], []).append(name)
        artifacts.setdefault(provenance[name], []).append(name)
        for parent in row["derived_from"]:
            children.setdefault(parent, []).append(name)
    roots = [name for name, row in rows.items() if row["withdrawn"] or row["source"] in sources
             or row["content_sha256"] in revoked["content"] or provenance[name] in revoked["artifacts"]]
    seen = set()
    while roots:
        name = roots.pop()
        if name not in seen:
            seen.add(name)
            content, artifact = rows[name]["content_sha256"], provenance[name]
            revoked["content"].add(content)
            revoked["artifacts"].add(artifact)
            roots.extend(copies.pop(content, ()))
            roots.extend(artifacts.pop(artifact, ()))
            roots.extend(children.get(name, ()))


def _check_acyclic(items: Mapping[str, Item]) -> None:
    """Resolve ancestors up front so cycles cannot be treated as valid provenance."""
    remaining = Counter({name: len(row["derived_from"]) for name, row in items.items()})
    descendants: dict[str, list[str]] = {}
    for name, row in items.items():
        for parent in row["derived_from"]:
            if parent not in items:
                raise ContractError("preprocessing_ancestor_unknown")
            descendants.setdefault(parent, []).append(name)
    ready = [name for name, count in remaining.items() if count == 0]
    visited = 0
    while ready:
        visited += 1
        for child in descendants.get(ready.pop(), ()):
            remaining[child] -= 1
            if remaining[child] == 0:
                ready.append(child)
    if visited != len(items):
        raise ContractError("preprocessing_cycle")
