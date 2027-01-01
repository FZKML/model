"""Replay a deterministic corpus of public synthetic aggregation rounds."""

import argparse
import resource
import sys
from copy import deepcopy
from time import perf_counter_ns
from typing import Any

from fzkml_common import ContractError, canonical, sha256

from ..reading import nearest_even
from .profiles import TOY, V1, V2, V3, protocol_profile
from .replay import accepted_digest, assess, context_digest, result_digest, seal_transcript

AT = "2026-01-02T00:00:00Z"
EXPIRES = "2026-02-01T00:00:00Z"
AFTER_EXPIRY = "2026-02-01T00:00:01Z"
EPOCH = 2


def identity(name: str) -> str:
    return sha256(f"synthetic:aggregation:{name}".encode())


def fixture(version: str) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Build a fixture with an independently calculated expected aggregate."""
    profile = protocol_profile(version)
    toy = version == TOY
    # The scalar inputs 10, 10 and 6 with weights 1, 2 and 1 retain #29's published result of 9.
    vectors = [[10], [10], [6]] if not toy else [[1, -3, 5, 6], [3, -1, 7, 0], [1, -2, 5, 6], [1, -1, 5, 0]]
    weights = [1, 2, 1, 4] if toy else [1, 2, 1]
    clients = [
        {"id": f"synthetic:client-{index}", "eligibility": identity(f"{version}/eligible/{index}"), "weight": weight}
        for index, weight in enumerate(weights)
    ]
    recipients = [f"synthetic:recipient-{index}" for index in range(3)]
    context = {
        "protocol": version, "source": profile.source, "mode": "synthetic_fixture",
        "session": "synthetic:federation", "round": 0, "policy_epoch": EPOCH, "parent_release": None,
        "model": {"id": "synthetic:one-model", "revision": "1", "digest": identity("model")},
        "representation": profile.representation, "encoding": profile.encoding, "shape": [2, 2] if toy else [1],
        "scale": 16, "adapter_target": "synthetic:linear-layer" if toy else None,
        "proof_key": None if toy else identity(f"{version}/key"),
        "key_epoch": {V1: 1, V2: 3, V3: 5, TOY: None}[version],
        "clients": clients, "recipients": recipients, "threshold": 2, "opened_at": AT, "expires_at": EXPIRES,
    }
    scope = context_digest(context)

    def event(kind: str, **data: Any) -> dict[str, Any]:
        return {"kind": kind, "data": data, "context": scope, "at": AT, "sequence": 1}

    def receipt(label: str) -> str:
        return identity(f"{scope}/{label}")

    enrolled = {
        f"enroll{index}": event("enroll", client=entry["id"], evidence=entry["eligibility"])
        for index, entry in enumerate(clients)
    }
    contributions = {
        f"admit{index}": event(
            "admit", client=entry["id"], evidence=receipt(f"local-check/{index}"),
            commitment=receipt(f"commitment/{index}"), weight=entry["weight"], vector=vectors[index],
            availability=[{"recipient": recipient, "receipt": receipt(f"availability/{index}/{recipient}")}
                          for recipient in recipients],
        )
        for index, entry in enumerate(clients)
    }
    accepted = accepted_digest(scope, {entry["data"]["client"]: entry["data"] for entry in contributions.values()})
    reservation = receipt("reservation")
    expected = [
        nearest_even(sum(weight * value for weight, value in zip(weights, column, strict=True)), sum(weights))
        for column in zip(*vectors, strict=True)
    ]
    events = enrolled | contributions | {
        "freeze": event("freeze", accepted=accepted),
        "reserve": event("reserve", accepted=accepted, evidence=reservation),
        **{f"share{index}": event("share_report", recipient=recipient, reservation=reservation,
                                  evidence=receipt(f"share-report/{index}"))
           for index, recipient in enumerate(recipients)},
        "complete": event("complete", reservation=reservation, output=expected),
        "release": event("release_report", result=result_digest(scope, accepted, reservation, expected),
                         evidence=receipt("release-report"), policy_receipt=receipt("release-policy-report")),
        "abort": event("abort", evidence=receipt("abort")),
        "client_drop": event("dropout", participant=clients[0]["id"], role="client", evidence=receipt("client-drop")),
        **{f"drop{index}": event("dropout", participant=recipient, role="recipient", evidence=receipt(f"drop/{index}"))
           for index, recipient in enumerate(recipients)},
    }
    return context, events


def numbered(events: dict[str, dict[str, Any]], names: list[str]) -> list[dict[str, Any]]:
    return [deepcopy(events[name]) | {"sequence": index} for index, name in enumerate(names, 1)]


def scenarios(version: str):
    """Yield labelled transcripts and fixed expected outcomes under one profile."""
    context, events = fixture(version)
    enroll = [name for name in events if name.startswith("enroll")]
    admit = [name for name in events if name.startswith("admit")]
    collected = enroll + admit
    frozen = collected + ["freeze"]
    reserved = frozen + ["reserve"]
    complete = reserved + ["share0", "share1", "complete"]
    released = complete + ["release"]
    variants = [
        ("empty", [], "collecting"),
        ("incomplete", enroll + ["admit0"], "collecting"),
        ("frozen", frozen, "frozen"),
        ("reserved", reserved, "reserved"),
        ("completed", complete, "completed"),
        ("release-threshold", released, "released"),
        ("release-three-observers", reserved + ["share2", "share1", "share0", "complete", "release"], "released"),
        ("client-withholding", enroll + ["client_drop"], "aborted"),
        ("recipient-withholding", collected + ["drop2"], "aborted"),
        ("one-recipient-unavailable-after-freeze", frozen + ["drop2", "reserve", "share0", "share1", "complete", "release"],
         "released"),
        ("two-recipients-unavailable-after-reserve", reserved + ["drop1", "drop2"], "aborted"),
        ("abort-after-reserve", reserved + ["abort"], "aborted"),
        ("abort-after-completion", complete + ["abort"], "aborted"),
        ("duplicate-enrollment", enroll + ["enroll0"], "duplicate_enrollment"),
        ("unregistered-contribution", ["admit0"], "client_not_enrolled"),
        ("duplicate-contribution", collected + ["admit0"], "duplicate_contribution"),
        ("missing-admission", enroll + admit[:-1] + ["freeze"], "incomplete_accepted_set"),
        ("client-dropout-after-freeze", frozen + ["client_drop"], "forbidden_transition"),
        ("share-before-reserve", frozen + ["share0"], "forbidden_transition"),
        ("duplicate-share-report", reserved + ["share0", "share0"], "duplicate_share_report"),
        ("one-share-below-threshold", reserved + ["share0", "complete"], "threshold_unavailable"),
        ("unavailable-recipient-reports", reserved + ["drop2", "share2"], "recipient_unavailable"),
        ("release-before-completion", reserved + ["release"], "forbidden_transition"),
        ("second-release", released + ["release"], "forbidden_transition"),
    ]
    for name, names, expected in variants:
        yield name, context, numbered(events, names), expected

    changes = [
        ("ineligible-client", "enroll0", {"client": "synthetic:unknown"}, "ineligible_client"),
        ("wrong-eligibility", "enroll0", {"evidence": identity("other-eligibility")}, "eligibility_mismatch"),
        ("wrong-commitment", "admit1", {"commitment": events["admit0"]["data"]["commitment"]}, "duplicate_commitment"),
        ("reused-check-receipt", "admit1", {"evidence": events["admit0"]["data"]["evidence"]}, "replayed_receipt"),
        ("wrong-weight", "admit0", {"weight": 3}, "weight_mismatch"),
        ("wrong-shape", "admit0", {"vector": [1, 2, 3]}, "invalid_vector_shape"),
        ("range-overflow", "admit0", {"vector": [81]}, "schema_violation"),
        ("missing-availability", "admit0", {"availability": []}, "availability_incomplete"),
        ("wrong-accepted-set", "freeze", {"accepted": identity("other-accepted")}, "accepted_set_mismatch"),
        ("wrong-reservation", "share0", {"reservation": identity("other-reservation")}, "reservation_mismatch"),
        ("incorrect-mean", "complete",
         {"output": [0] * len(events["complete"]["data"]["output"])}, "aggregate_mismatch"),
        ("wrong-result", "release", {"result": identity("other-result")}, "result_identity_mismatch"),
    ]
    for name, target, altered, expected in changes:
        trace = numbered(events, released)
        trace[released.index(target)]["data"].update(altered)
        yield name, context, trace, expected

    for name, changed, expected in [
        ("stale-event", {"context": identity("previous-round")}, "event_context_mismatch"),
        ("event-out-of-order", {"sequence": 2}, "event_order_mismatch"),
        ("malformed-event", {"surprise": True}, "unknown_field"),
    ]:
        trace = numbered(events, released)
        trace[0].update(changed)
        yield name, context, trace, expected

    on_time = numbered(events, ["enroll0", "admit0"])
    on_time[-1]["at"] = EXPIRES
    yield "admission-at-deadline", context, on_time, "collecting"
    stale = numbered(events, ["enroll0", "admit0"])
    stale[-1]["at"] = AFTER_EXPIRY
    yield "expired-admission", context, stale, "admission_window_expired"


def replay() -> dict[str, Any]:
    cases = []
    versions = (V1, V2, TOY)
    all_cases = [(version, *case) for version in versions for case in scenarios(version)]
    candidate, _ = fixture(V3)
    unknown = candidate | {"protocol": "synthetic:future-v99"}
    all_cases.extend(((V3, "inactive-candidate", candidate, [], "inactive_candidate"),
                      (unknown["protocol"], "unknown-version", unknown, [], "unknown_protocol")))
    for version, name, context, events, expected in all_cases:
        at = events[-1]["at"] if events else AT
        try:
            transcript = seal_transcript(context, events, policy_epoch=EPOCH, at=at)
            receipt = assess(transcript, expected_context=context_digest(context), policy_epoch=EPOCH, at=at)
            observed = receipt["payload"]["phase"]
            digest = receipt["envelope"]["digest"]
        except ContractError as error:
            observed = error.code
            digest = None
        cases.append({"protocol": version, "case": name, "expected": expected, "observed": observed,
                      "assessment": digest})
    return {"schema_version": "1.0.0", "scope": "synthetic_only", "scenarios": cases,
            "disagreements": sum(case["observed"] != case["expected"] for case in cases)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure", action="store_true", help="Include local replay wall time and process high-water RSS.")
    args = parser.parse_args()
    start = perf_counter_ns()
    report = replay()
    if args.measure:
        report["local_replay"] = {
            "elapsed_ns": perf_counter_ns() - start,
            "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
        }
    sys.stdout.buffer.write(canonical(report) + b"\n")
    return int(report["disagreements"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
