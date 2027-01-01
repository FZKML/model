"""Call existing synthetic fixtures and checkers at the capstone's evidence boundaries."""

from dataclasses import replace
from fractions import Fraction
from typing import Any

from defensive_ml_support import ApprovedUpdate, check_update
from engineering_query.citations import resolve
from engineering_query.demo import request
from engineering_query.service import NEEDS
from fzkml_common import ContractError, Record, canonical, load, payload_digest, seal, sha256
from gateway.statements import Passage, read_statements
from patch_support import FIXED
from pipeline_support import PipelineWorld, Prepared, Proposal
from privacy.assess import seal_assessment
from test_patch_lifecycle import BAD, FILES, GOOD, WEAK_TEST
from toy_privacy import case as privacy_case, view as privacy_view
from verdict_support import SUBJECT, VerdictWorld

from conformance.aggregation import OFFSET, decode_sum
from conformance.reading import _Refused

from ..source_replay.replay import Oracle
from ..source_replay.scenarios import CORE, LIB, MANIFEST, OS, Scenario
from .fixtures import Case

ACTOR = {"id": "tool:capstone", "role": "producer"}
WEIGHTS = (1, 2, 1)


def digest(record: Record) -> str:
    return record["envelope"]["digest"]


def source_evidence(world, fixture: Scenario, fault: str) -> tuple[Record, list[dict[str, Any]], list[dict]]:
    """Resolve the current citations, then verify the exact source quotations."""
    asked = request(world, fixture.question, fixture.symbol, "r1", destination="local_model")
    if fault == "stale_pin":
        asked["repositories"][1]["commit"] = world.commits[OS, "r2"]
    if fault in ("missing_core", "revoked_source"):
        world.withdraw_right(CORE, LIB)
    if fault == "missing_os":
        world.withdraw_right(OS, MANIFEST)
    access = world.access("local_model")
    record = world.engine.ask(access, asked, world.now)
    items = record["payload"]["items"]
    if fault == "revoked_after_retrieval":
        world.withdraw_right(CORE, LIB)
        access = world.access("local_model")
    if len(items) != 2 or record["payload"]["status"] != "answered":
        raise ContractError("source_not_permitted" if fault == "revoked_source" else "source_incomplete")
    oracle = Oracle(fixture)
    citations, passages = [], []
    try:
        with access.hold(NEEDS["local_model"], [item["source"] for item in items], world.now):
            for item in items:
                cited = item["citation"].copy()
                if fault == "tampered_citation":
                    cited["commit"] = "f" * 40
                pinned = world.workspace.get(cited["repository"], cited["commit"])
                if pinned is None:
                    raise ContractError("source_incomplete")
                text = resolve(world.workspace.view(pinned, frozenset({cited["path"]})), cited)
                matches = [need for need in fixture.before.needs
                           if oracle.matches(need, cited, text) and item["status"] == need.state and item["role"] == need.role]
                if len(matches) != 1 or not oracle.permitted(cited, gateway=True):
                    raise ContractError("source_incomplete")
                citations.append(cited)
                passages.append(Passage(f"p{len(passages) + 1}", cited, item["source"], (item["role"],), text))
    except ContractError as error:
        if fault == "revoked_after_retrieval":
            raise ContractError("source_not_permitted") from error
        raise
    if {citation["repository"] for citation in citations} != {CORE, OS}:
        raise ContractError("source_incomplete")
    quoted = [{"text": passage.text, "quotes": [{"passage": passage.id, "text": passage.text}]}
              for passage in passages]
    if fault == "unsupported_source_claim":
        quoted[0]["text"] += " 999999"
    statements = read_statements(canonical({"schema_version": "1.0.0", "insufficient": False, "statements": quoted}).decode(), passages)
    return record, citations, [quote.digest() for statement in statements for quote in statement.quotes]


def check_updates(case: Case, context: str, model: str) -> dict[str, Any]:
    bindings = []
    alerts = 0
    for index, value in enumerate(case.updates):
        payload = {"participant": f"toy:participant-{index}", "round": context, "model": model,
                   "adapter": payload_digest({"model": model, "representation": "scalar_fixture"}),
                   "coordinates": [value, 0]}
        specified = canonical(payload)
        approved = ApprovedUpdate(payload["participant"], payload["round"], model, payload["adapter"], sha256(specified))
        if index == 0:
            changes = {
                "malformed_update": {"coordinates": [value]},
                "stale_update": {"round": "toy:previous-round"},
                "wrong_update_model": {"model": payload_digest({"model": "other"})},
                "altered_update": {"coordinates": [value, 1]},
            }
            payload.update(changes.get(case.fault, {}))
        observed = check_update(canonical(payload), approved)
        alerts += observed.alert
        bindings.append(approved.digest)
    return {"updates": bindings, "anomaly_flags": alerts}


def aggregate(case: Case) -> dict[str, Any]:
    weights = (0, 2, 1) if case.fault == "bad_weight" else WEIGHTS
    numerator = sum(weight * value for weight, value in zip(weights, case.updates, strict=True))
    encoded = numerator + OFFSET * sum(weights)
    if case.fault == "bad_sum":
        encoded += 1
    try:
        found, denominator, rounded = decode_sum(list(weights), encoded)
    except _Refused as error:
        raise ContractError("invalid_aggregate") from error
    exact = Fraction(numerator, sum(weights))
    if (found, denominator, rounded) != (numerator, sum(weights), round(exact)):
        raise ContractError("aggregate_mismatch")
    return {"weights": list(weights), "weighted_sum": found, "denominator": denominator, "rounded": rounded,
            "exact": {"numerator": exact.numerator, "denominator": exact.denominator}}


def privacy(case: Case, numeric: dict[str, Any], at: str) -> tuple[Record, Record]:
    proposal = privacy_case()
    # The synthetic release candidate is separately scoped to a hypothetical accounted result.
    # It never aliases the clean aggregate bytes.
    candidate = payload_digest({"round": case.name, "artifact": "unreleased_mock_noisy_model", "numeric": numeric})
    proposal["releases"][-1]["payload"] = candidate
    proposal["observations"][-1]["payload"] = candidate
    if case.fault == "unaccounted_retry":
        proposal["reservations"].pop(1)
    if case.fault == "missing_observer":
        privacy_view(proposal, "network", "witness")["treatment"] = "unknown"
    offered = seal(kind="observer.case", subject_id=f"synthetic:capstone:{case.name}:privacy", payload=proposal,
                   purpose="evaluation", actor=ACTOR, policy_epoch=0, created_at=at, outcome="NO_DECISION")
    return offered, seal_assessment(offered, actor=ACTOR, created_at=at)


class Interrupted(BaseException):
    """Simulated interruption before a proposal receives its test receipts."""


def patch(case: Case) -> tuple[list[Record], str, dict[str, Any] | None]:
    world = PipelineWorld(files={**FILES, ".github/workflows/checks.yml": b"name: synthetic-fixture\n"})
    try:
        if case.fault == "unsafe_patch":
            prepared = Prepared(world, edit={".github/workflows/checks.yml": b"name: changed\n"}, paths=(".github",))
            result = prepared.grant().run()
            if prepared.reads or world.backend.calls or world.left_over():
                raise ContractError("unexpected_patch_work")
            return [result.record], result.record["payload"]["reason"], None
        if case.fault == "expired_patch_lease":
            prepared = Prepared(world, expires_at="2030-01-01T00:02:00Z").grant()
            world.time = "2030-01-01T00:02:30Z"
            result = prepared.run()
            if world.left_over():
                raise ContractError("cleanup_incomplete")
            return [result.record], result.record["payload"]["reason"], None

        edit = {"src/sum.py": FIXED}
        if case.fault == "patch_outside_scope":
            edit["docs/guide.md"] = b"# Proposed out-of-scope edit\n"
        if case.fault == "weak_test":
            edit["tests/test_sum.py"] = WEAK_TEST
        work = Proposal(world, "repair", edit, BAD, GOOD, GOOD if case.fault == "weak_test" else None,
                        paths=("src", "tests"))
        if case.fault == "interrupted_patch":
            def stop(_):
                raise Interrupted
            try:
                work.run(stop)
            except Interrupted:
                releases = {work.lease: work.release()}
                world.pipeline.recover(releases)
                closed = world.proposing.recover(releases)
                if len(closed) != 1 or world.proposing.recover({}) or world.left_over():
                    raise ContractError("cleanup_incomplete")
                [record] = [row for row in world.store.records.history("pipeline.proposal")
                            if row["payload"]["state"] == "DESTROYED"]
                return [work.plan, record], record["payload"]["reason"], None
            raise ContractError("interruption_not_observed")

        tests = []

        def capture_tests(captured):
            shown = work.show(captured)
            for record in (shown.before, shown.after, shown.original):
                if record is not None:
                    encoded, worker = record
                    tests.extend([load(encoded), worker])
            return shown

        result = work.run(capture_tests)
        if world.left_over():
            raise ContractError("cleanup_incomplete")
        records = [work.plan, *tests, result.record]
        if result.succeeded and result.proposal is not None and result.diff is not None:
            records.append(result.proposal)
            change = result.record["payload"]["change"]
            if change["digest"] != sha256(result.diff):
                raise ContractError("patch_identity_mismatch")
            return records, "proposal_ready", {
                "base": world.base, "diff": change["digest"], "tree": change["new_tree"],
                "proposal": digest(result.proposal), "path": "src/sum.py",
                "implementation": FIXED.decode(), "tests": ["test_add", "test_other"], "boundary": "mock_worker",
            }
        return records, result.record["payload"]["reason"], None
    finally:
        world.close()


def release_verdict(base: str) -> Record:
    """Ask the existing verifier about the proposed base with no independent acceptance."""
    world = VerdictWorld()
    try:
        subject = SUBJECT | {"commit": base}
        return world.judge([], subject=subject, current_commit=base, review=None,
                           inventory=world.inventory([], subject=subject), artifacts={})
    finally:
        world.close()


def crypto_draft(case: Case) -> Record:
    from domain_reasoning.crypto_assurance.assurance import assess
    from domain_reasoning.crypto_assurance.synthetic import changed, fixture
    operation, desk = fixture("aes_256_gcm")
    if case.fault == "crypto_key_revoked":
        desk = replace(desk, is_revoked=lambda identity: identity == operation["payload"]["key_handle"])
    if case.fault == "crypto_purpose_swap":
        operation = changed(operation, purpose="artifact_integrity")
    return assess(operation, desk)


def proof_draft(case: Case, model: dict[str, str], context: str, numeric: dict[str, Any]) -> list[Record]:
    from conformance.zkml.evidence import ReceiptPin, assess
    from conformance.zkml.relations import public_inputs, seal_relation
    from conformance.zkml.synthetic import ARTIFACT, AT, EPOCH, fixture, recorded_run

    example, _ = fixture("quantized_linear", 0)
    payload = example["payload"]
    commitment = payload_digest({"context": context, "purpose": "synthetic_weight_commitment", "weights": list(WEIGHTS)})
    relation = seal_relation(payload | {
        "model": {**model, "weight_commitment": commitment}, "round_id": case.name, "dimensions": [1, 3],
        "witness_shapes": {"features": [3], "weights": [1, 3], "bias": [1]},
        "numeric": payload["numeric"] | {"scale": 16}, "outputs": [numeric["rounded"]],
    }, subject_id=f"synthetic:capstone:{case.name}:relation", policy_epoch=EPOCH, at=AT)
    statement = public_inputs(relation)
    if case.fault in ("wrong_proof_statement", "wrong_weight_commitment"):
        index = 32 if case.fault == "wrong_weight_commitment" else -1
        statement[index] = str(int(statement[index]) + 1)
    run = recorded_run(relation, statement=statement)
    result = assess(relation, at=AT, epoch=EPOCH,
                    witness={"features": list(case.updates), "weights": [4, 8, 4], "bias": [0]},
                    run=run, pin=ReceiptPin(digest(relation), digest(run), sha256(ARTIFACT), EPOCH))
    return [relation, run, result]


def round_draft(case: Case, model: dict[str, str], context: str, numeric: dict[str, Any]) -> list[Record]:
    from conformance.rounds.profiles import V2
    from conformance.rounds.replay import accepted_digest, assess, context_digest, seal_transcript
    from conformance.rounds.synthetic import AT, EPOCH, fixture, numbered

    draft, events = fixture(V2)
    draft.update(model=model, session=f"synthetic:{context}")
    scope = context_digest(draft)
    enroll = [f"enroll{i}" for i in range(3)]
    admits = [f"admit{i}" for i in range(3)]
    for name, value in zip(admits, case.updates, strict=True):
        events[name]["data"]["vector"] = [value]
    accepted = accepted_digest(scope, {events[name]["data"]["client"]: events[name]["data"] for name in admits})
    for name in ("freeze", "reserve"):
        events[name]["data"]["accepted"] = accepted
    events["complete"]["data"]["output"] = [numeric["rounded"]]
    names = enroll + admits + ["freeze", "reserve", "share0", "share1", "complete"]
    if case.fault == "round_duplicate_contribution":
        names.insert(4, "admit0")
    if case.fault == "round_below_threshold":
        names.remove("share1")
    rows = numbered(events, names)
    for row in rows:
        row["context"] = scope
    if case.fault == "round_wrong_context":
        rows[0]["context"] = context_digest(fixture(V2)[0])
    offered = seal_transcript(draft, rows, policy_epoch=EPOCH, at=AT)
    return [offered, assess(offered, expected_context=scope, policy_epoch=EPOCH, at=AT)]
