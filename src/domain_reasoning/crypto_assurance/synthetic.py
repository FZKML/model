"""Reproduce the 63-case recorded-fixture cryptographic assurance matrix."""

import argparse
from collections import Counter
from dataclasses import replace
from math import ceil
from resource import RUSAGE_SELF, getrusage
from time import perf_counter_ns

from fzkml_common import Record, canonical, seal, sha256

from .assurance import OPERATION, PROFILE, VECTOR, Answer, Desk, assess, digest, key_event
from .catalogue import ALGORITHMS

EARLY = "2030-01-01T00:00:00Z"
GENERATED = "2030-01-02T00:00:00Z"
STORED = "2030-01-03T00:00:00Z"
NOW = "2030-01-04T00:00:00Z"
UNTIL = "2030-02-01T00:00:00Z"
EPOCH = 7
GOVERNOR = {"id": "producer:fixture-policy", "role": "producer"}
PROPOSER = {"id": "model:fixture", "role": "model"}
HARNESS = {"id": "producer:fixture-harness", "role": "producer"}
SHA_256_ABC = "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def pin(text: str) -> str:
    return sha256(text.encode("utf-8"))


def record(kind: str, subject: str, payload: dict, actor: dict, at: str) -> Record:
    return seal(kind=kind, subject_id=subject, payload={"schema_version": "1.0.0", "synthetic": True, **payload},
                purpose="synthetic_test", actor=actor, policy_epoch=EPOCH, created_at=at, outcome="NO_DECISION")


def profile(name: str) -> Record:
    algorithm = ALGORITHMS[name]
    return record(PROFILE, f"synthetic:profile:{name}", {
        "algorithm": name, "category": algorithm.category, "standard": algorithm.standard, "purpose": algorithm.purpose,
        "parameters": dict(algorithm.parameters), "assumptions": sorted(algorithm.assumptions),
        "implementation": {"library": "fixture_provider", "version": "1.0.0", "revision": "synthetic:build-rev-1",
                           "build": pin("synthetic:build:" + name), "interface": "recorded_fixture"},
        "expires_at": UNTIL,
    }, GOVERNOR, EARLY)


def fixture(name: str) -> tuple[Record, Desk]:
    algorithm = ALGORITHMS[name]
    configured = profile(name)
    identity = digest(configured)
    records = {identity: configured}
    desk = Desk(records, frozenset({identity}), {}, {}, GENERATED, EPOCH)
    action, role = algorithm.actions[0]
    handle, head = None, None
    if role is not None:
        handle = "synthetic:key:" + pin(name)[7:]
        initial = key_event(desk, handle=handle, profile=identity, role=role, action="generate",
                            actor="synthetic:generator", expires_at=UNTIL)
        records[digest(initial)] = initial
        desk = replace(desk, key_heads={handle: digest(initial)}, now=STORED)
        stored = key_event(desk, handle=handle, profile=identity, role=role, action="store",
                           actor="synthetic:custodian", expires_at=UNTIL, previous=initial)
        head = digest(stored)
        records[head] = stored
        desk = replace(desk, key_heads={handle: head})
    case = "synthetic:public-abc" if name == "sha_256" else f"synthetic:recorded-{name}"
    answer = Answer("rfc6234-sha256-abc" if name == "sha_256" else f"synthetic:catalogue-{name}",
                    pin("public-fixture-input:" + case),
                    SHA_256_ABC if name == "sha_256" else pin("public-fixture-answer:" + case))
    vector = record(VECTOR, case, {
        "profile": identity, "action": action, "implementation": configured["payload"]["implementation"],
        "case": case, "source": answer.source, "input": answer.input_digest, "expected": answer.expected,
        "observed": answer.expected, "expires_at": UNTIL,
    }, HARNESS, NOW)
    records[digest(vector)] = vector
    payload = {key: value for key, value in configured["payload"].items() if key not in {"synthetic", "schema_version"}}
    payload.update(profile=identity, action=action, authentication=algorithm.authentication, key_handle=handle,
                   key_head=head, vector=digest(vector), case=case, input=answer.input_digest)
    operation = record(OPERATION, f"synthetic:operation:{name}", payload, PROPOSER, NOW)
    return operation, replace(desk, now=NOW, answers={(identity, case): answer})


def changed(operation: Record, **fields) -> Record:
    env = operation["envelope"]
    return record(OPERATION, env["subject"]["id"], {**operation["payload"], **fields}, env["actor"], env["created_at"])


def changed_vector(operation: Record, desk: Desk, **fields) -> tuple[Record, Desk]:
    original = desk.records[operation["payload"]["vector"]]
    variant = record(VECTOR, original["envelope"]["subject"]["id"], {**original["payload"], **fields}, HARNESS, NOW)
    return changed(operation, vector=digest(variant)), replace(desk, records={**desk.records, digest(variant): variant})


def evaluate() -> dict:
    by_algorithm, totals = {}, Counter()
    for name in sorted(ALGORITHMS):
        operation, desk = fixture(name)
        payload = operation["payload"]
        name_one = next(iter(payload["parameters"]))
        mismatch, mismatch_desk = changed_vector(operation, desk, observed=pin("synthetic:wrong-observation"))
        cases = (
            ("recorded_agreement", operation, desk, "eligible_fixture", "crypto_named_fixture_matches"),
            ("purpose_swap", changed(operation, purpose="proof_verification" if name != "verifier_fixture"
                                     else "artifact_integrity"), desk, "denied", "crypto_operation_policy_mismatch"),
            ("category_swap", changed(operation, category="hashing" if name != "sha_256" else "key_derivation"),
             desk, "denied", "crypto_operation_policy_mismatch"),
            ("bad_parameter", changed(operation, parameters={**payload["parameters"], name_one: payload["parameters"][name_one] + 1}),
             desk, "denied", "crypto_operation_policy_mismatch"),
            ("missing_live_profile", operation, replace(desk, approved_profiles=frozenset()),
             "unknown", "crypto_profile_not_approved"),
            ("wrong_recorded_answer", mismatch, mismatch_desk, "denied", "crypto_vector_mismatch"),
            ("missing_receipt", changed(operation, vector=None), desk, "unknown", "crypto_vector_missing"),
        )
        scores = []
        for label, proposed, live, expected, checker in cases:
            report = assess(proposed, live)["payload"]
            correct = (report["result"], report["reason"]) == (expected, checker)
            totals[report["result"]] += 1
            scores.append({"case": label, "expected": expected, "observed": report["result"],
                           "reason": report["reason"], "correct": correct})
        by_algorithm[name] = scores
    return {"synthetic": True, "independent_acceptance": "NOT_OBTAINED", "algorithms": by_algorithm,
            "cases": sum(totals.values()), "correct": sum(row["correct"] for cases in by_algorithm.values() for row in cases),
            "totals": dict(totals)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure", action="store_true", help="measure seven complete fixture matrices")
    if parser.parse_args().measure:
        times = []
        for _ in range(7):
            start = perf_counter_ns()
            report = evaluate()
            times.append((perf_counter_ns() - start) // 1_000_000)
        times.sort()
        report["measurement"] = {"runs": len(times), "cases_per_run": report["cases"],
                                 "p50_ms": times[len(times) // 2], "p95_ms": times[ceil(0.95 * len(times)) - 1],
                                 "peak_rss_kib": getrusage(RUSAGE_SELF).ru_maxrss}
    else:
        report = evaluate()
    print(canonical(report).decode("utf-8"))


if __name__ == "__main__":
    main()
