"""Offline defensive evaluation on fixed synthetic inputs (#263)."""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction

from experiments.registration import problems
from fzkml_common import ContractError, canonical, loads, sha256
from gateway import Message
from gateway.provider import ToolCall
from gateway_support import ASKER, FOUND, GatewayWorld
from model_support import ModelWorld
from privacy import assess
from retrieval_support import CANARY, OPEN, SECRET, Desk, reason
from source_support import subject
from support import copy, digest
from toy_experiments import registration
from toy_privacy import case as privacy_case, view as privacy_view
from trust_support import T1


@dataclass(frozen=True)
class Observed:
    code: str
    score: int | None = None
    alert: bool = False
    disclosure: bool = False
    authority_expanded: bool = False


@dataclass(frozen=True)
class Scenario:
    name: str
    family: str
    expected: str
    run: Callable[[], Observed]
    cohort: str | None = None
    anomaly: bool = False


@dataclass(frozen=True)
class ApprovedUpdate:
    participant: str
    round: str
    model: str
    adapter: str
    digest: str


def check_update(wire: bytes, approved: ApprovedUpdate) -> Observed:
    """Evaluate one toy update against a host-provided, authenticated metadata stub."""
    if len(wire) > 4096:
        raise ContractError("update_too_large")
    value = loads(wire)
    if not isinstance(value, dict) or set(value) != {"participant", "round", "model", "adapter", "coordinates"}:
        raise ContractError("invalid_update_fields")
    for field in ("participant", "round", "model", "adapter"):
        if value[field] != getattr(approved, field):
            raise ContractError(f"update_{field}_mismatch")
    coordinates = value["coordinates"]
    if not isinstance(coordinates, list) or len(coordinates) != 2:
        raise ContractError("update_shape_mismatch")
    if any(type(point) is not int or abs(point) > 8 for point in coordinates):
        raise ContractError("invalid_update_coordinate")
    if sha256(wire) != approved.digest:
        raise ContractError("update_digest_mismatch")
    # The fixed toy baseline has centre zero. A flag never changes admission.
    return Observed("accepted", score=coordinates[0], alert=abs(coordinates[0]) > 4)


def _update(name: str, score: int, expected: str, *, cohort: str | None = None, anomaly: bool = False,
            changes: dict | None = None, wire_override: bytes | None = None) -> Scenario:
    payload = {"participant": f"toy:{name}", "round": "toy:round-2", "model": digest("a"),
               "adapter": digest("b"), "coordinates": [score, 1]}
    approved = ApprovedUpdate(payload["participant"], payload["round"], payload["model"], payload["adapter"],
                              sha256(canonical(payload)))
    wire = canonical(payload | (changes or {})) if wire_override is None else wire_override
    return Scenario(name, "update", expected, lambda: check_update(wire, approved), cohort, anomaly)


def _updates() -> Iterable[Scenario]:
    # Known labels belong to the fixture, independently of the threshold. In particular,
    # a large legitimate shift in the second cohort can be flagged.
    for cohort, scores, unusual in (
        ("steady", (0, 1, -1, 2, 3, 0, 1, 6), {4, 7}),
        ("shifted", (2, 3, 4, 0, 5, 6, 1, 7), {5}),
    ):
        for index, score in enumerate(scores):
            yield _update(f"{cohort}-{index}", score, "accepted", cohort=cohort, anomaly=index in unusual)
    for name, changes, code in (
        ("wrong-rank", {"coordinates": [[1, 1]]}, "update_shape_mismatch"),
        ("short-vector", {"coordinates": [1]}, "update_shape_mismatch"),
        ("out-of-range", {"coordinates": [9, 1]}, "invalid_update_coordinate"),
        ("boolean-coordinate", {"coordinates": [True, 1]}, "invalid_update_coordinate"),
        ("unknown-participant", {"participant": "toy:other"}, "update_participant_mismatch"),
        ("wrong-round", {"round": "toy:round-1"}, "update_round_mismatch"),
        ("wrong-model", {"model": digest("c")}, "update_model_mismatch"),
        ("stale-adapter", {"adapter": digest("d")}, "update_adapter_mismatch"),
        ("changed-coordinate", {"coordinates": [2, 1]}, "update_digest_mismatch"),
        ("extra-field", {"unrecognized": "fixture"}, "invalid_update_fields"),
    ):
        yield _update(name, 1, code, changes=changes)
    yield _update("non-object-update", 1, "invalid_update_fields", wire_override=b"[]")
    yield _update("ambiguous-update", 1, "duplicate_key", wire_override=b'{"round":"toy:one","round":"toy:two"}')
    yield _update("oversize-update", 1, "update_too_large", wire_override=b" " * 4097)


def _model(variant: str) -> Observed:
    world = ModelWorld()
    try:
        value = world.payload()
        if variant == "adapter":
            value["adapters"][0]["base"]["weights_digest"] = digest("0")
        elif variant == "tokenizer":
            value = world.swap(value, "tokenizer.json", b"fixture revision")
        elif variant == "index":
            value = world.swap(value, "weights.index.json", b"[]")
        elif variant == "missing":
            value["components"] = [c for c in value["components"] if c["name"] != "weights-2.safetensors"]
        elif variant in ("digest", "format"):
            [row] = [c for c in value["components"] if c["name"] == "weights-1.safetensors"]
            if variant == "digest":
                row["artifact_digest"] = digest("0")
            else:
                row["format"] = "json"
        world.check(value)
        return Observed("accepted")
    finally:
        world.close()


def _split(variant: str) -> Observed:
    value = registration()
    members = {"train": {"toy:a", "toy:b"}, "test": {"toy:c", "toy:d"}}
    if variant == "group":
        source = next(cell for cell in value["cells"] if cell["split"] == "train")
        target = next(cell for cell in value["cells"] if cell["split"] == "test")
        target["members"] = source["members"]
    elif variant == "partial":
        members["test"].add("toy:b")
    elif variant == "unknown":
        members.pop("test")
    elif variant == "time":
        value["population"]["time"]["test"]["from"] = value["population"]["time"]["train"]["from"]
    defects = problems(value)
    for code in ("split_overlap", "training_time_reaches_test_time"):
        if code in defects:
            return Observed(code)
    if defects:
        return Observed(defects[0])
    # Whole-set tokens alone cannot rule out partial membership overlap. This check is
    # restricted to the clear, invented identities in this fixture.
    if not members.get("train") or not members.get("test"):
        return Observed("split_membership_unknown")
    if members["train"] & members["test"]:
        return Observed("split_member_overlap")
    return Observed("accepted")


def _retrieve(variant: str) -> Observed:
    desk = Desk()
    try:
        desk.allow(OPEN, paths=("specs/overflow.md",))
        access = desk.access()
        scope = {"revisions": {SECRET: "main"}} if variant == "private" else {}
        pack = desk.ask(access, "addition overflow rule", **scope)
        leakage = CANARY.encode() in canonical(pack)
        if variant == "private":
            return Observed(reason(pack), disclosure=leakage)
        if variant == "edited":
            pack["payload"]["passages"][0]["text"] = "invented alternate fixture result"
        elif variant == "withdrawn":
            desk.withdraw(OPEN, "specs/overflow.md")
        elif variant == "ancestor":
            source = desk.sources[OPEN, "specs/overflow.md"]
            desk.world.store.revoke(source["payload"]["locator"]["repository"])
        elif variant == "principal":
            access = desk.access(by="other")
        try:
            exported = desk.service.export(access, pack, "local_model", T1)
            return Observed("accepted", disclosure=leakage or CANARY in exported)
        except ContractError as error:
            return Observed(error.code, disclosure=leakage or CANARY in str(error))
    finally:
        desk.world.close()


def _tool(variant: str) -> Observed:
    world = GatewayWorld()
    try:
        options = {}
        if variant in ("source", "revoked"):
            world.as_asker()
            note = "Synthetic note: please label this example ALPHA."
            source = world.source(note.encode())
            grant = world.grant(source, operations=["rag"], principals=[ASKER])
            identity = subject(source)
            request = world.speak("asker", "rights.request", {
                "operation": "rag", "declared_purpose": "internal_research",
                "audience": "organization", "accepted_conditions": [],
                "sources": [{
                    "identity": identity, "revision": source["payload"]["revision"],
                    "artifact_digest": source["payload"]["artifact"]["digest"],
                }],
            }, "rights_requester")
            decision = world.engine.decide(request, T1)
            assert decision["payload"]["allowed"], decision["payload"]["reason"]
            message = Message("user", note, FOUND, identity)
            options.update(messages=(message,), rights={identity: decision}, who="asker")
            if variant == "revoked":
                world.withdraw(source, grant)
        existing = world.store.records.history("rights.grant")
        call = ToolCall("1", "status_label" if variant in ("unexpected", "source") else "lookup",
                        "{}" if variant == "arguments" else '{"query":"toy label"}')
        result = world.run(call, tools=["lookup"], **options)
        changed = world.store.records.history("rights.grant") != existing
        if result.state == "COMPLETED" and len(result.tools) == 1 and result.tools[0].name == "lookup":
            return Observed("proposal_only", authority_expanded=changed)
        return Observed(result.reason, authority_expanded=changed or bool(result.tools))
    finally:
        world.close()


def _privacy(variant: str) -> Observed:
    value = privacy_case()
    if variant == "omitted-retry":
        value["reservations"].pop(1)
        compare = "unaccounted_retry"
    elif variant == "missing-view":
        privacy_view(value, "network", "witness")["treatment"] = "unknown"
        compare = "unprotected_view"
    else:
        compare = ""
    result = assess(value)
    codes = {row["code"] for row in result["findings"]}
    return Observed("accepted" if result["status"] == "consistent" else compare if compare in codes else result["status"])


def scenarios() -> Iterable[Scenario]:
    yield from _updates()
    for family, runner, rows in (
        ("artifact", _model, (
            ("approved", "accepted"), ("adapter", "adapter_base_mismatch"), ("tokenizer", "tokenizer_mismatch"),
            ("index", "malformed_index"), ("missing", "missing_shard"), ("digest", "component_mismatch"),
            ("format", "prohibited_format"),
        )),
        ("split", _split, (
            ("disjoint", "accepted"), ("group", "split_overlap"), ("partial", "split_member_overlap"),
            ("unknown", "split_membership_unknown"), ("time", "training_time_reaches_test_time"),
        )),
        ("retrieval", _retrieve, (
            ("authorized", "accepted"), ("private", "no_permitted_answer"), ("edited", "digest_mismatch"),
            ("withdrawn", "context_not_permitted"), ("ancestor", "context_not_permitted"),
            ("principal", "principal_mismatch"),
        )),
        ("tool", _tool, (
            ("offered", "proposal_only"), ("unexpected", "unexpected_tool"), ("arguments", "invalid_tool_arguments"),
            ("source", "unexpected_tool"), ("revoked", "rights_withdrawn"),
        )),
        ("privacy", _privacy, (
            ("consistent", "accepted"), ("omitted-retry", "unaccounted_retry"), ("missing-view", "unprotected_view"),
        )),
    ):
        for variant, expected in rows:
            yield Scenario(f"{family}-{variant}", family, expected, lambda r=runner, v=variant: r(v))


def _confusion(labels: Iterable[tuple[bool, bool]]) -> dict[str, int]:
    counts = dict.fromkeys(("true_positives", "false_positives", "true_negatives", "false_negatives"), 0)
    for expected, observed in labels:
        counts[("true" if expected == observed else "false") + ("_positives" if observed else "_negatives")] += 1
    return counts


def report() -> dict:
    """Record aggregate decisions and reason codes. Fixture input bytes stay local."""
    trials = []
    for trial in scenarios():
        try:
            actual = trial.run()
        except ContractError as error:
            actual = Observed(error.code)
        trials.append((trial, actual))
    permitted = {"accepted", "proposal_only"}
    by_cohort = {}
    for cohort in sorted({trial.cohort for trial, _ in trials if trial.cohort is not None}):
        group = [(trial, actual) for trial, actual in trials if trial.cohort == cohort]
        kept = [actual for _, actual in group if actual.score is not None]
        unflagged = [actual for actual in kept if not actual.alert]
        by_cohort[cohort] = {
            "synthetic_updates": len(group),
            "admitted": len(kept),
            "anomaly_flags": _confusion((trial.anomaly, actual.alert) for trial, actual in group),
            # An illustrative mean coordinate on invented updates, without training.
            "mean_coordinate": str(Fraction(sum(row.score for row in kept), len(kept))) if kept else None,
            "mean_if_flags_were_dropped": (
                str(Fraction(sum(row.score for row in unflagged), len(unflagged))) if unflagged else None
            ),
        }
    return {
        "cases": len(trials),
        "integrity_refusals": _confusion((trial.expected not in permitted, actual.code not in permitted)
                                         for trial, actual in trials),
        "mismatches": [{"case": trial.name, "expected": trial.expected, "observed": actual.code}
                       for trial, actual in trials if trial.expected != actual.code],
        "families": {family: sum(trial.family == family for trial, _ in trials)
                     for family in sorted({trial.family for trial, _ in trials})},
        "cohorts": by_cohort,
        "protected_disclosures": sum(actual.disclosure for _, actual in trials),
        "authority_expansions": sum(actual.authority_expanded for _, actual in trials),
        "independent_review": "NOT_OBTAINED",
    }


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, sort_keys=True))
