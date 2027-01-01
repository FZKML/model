"""Generate and rehearse the public synthetic curriculum without a model."""

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fzkml_common import Record, canonical, seal, sha256

from ..split import alike, sketch
from .catalogue import PUBLIC_PRACTICE_MARKER, evidence_pin, pin
from .compiler import SCREEN, TASK, SourceRight, _exposure, compile_curriculum, digest, record_withdrawal

NOW = "2030-07-01T00:00:00Z"
CUTOFF = "2030-04-01T00:00:00Z"
UNTIL = "2030-08-01T00:00:00Z"
EXPIRY = "2030-09-01T00:00:00Z"
EARLY = "2030-01-01T00:00:00Z"
LATE = "2030-05-01T00:00:00Z"
PRINCIPAL = "synthetic:curriculum-compiler"
NAME = "synthetic:engineering-practice"
SITES = {"synthetic:alpha": "train", "synthetic:beta": "validation", "synthetic:gamma": "test"}
SEED = 413
PUBLIC = ("Which migratory seabirds compare the tide clock to the shadow of a lighthouse in the invented story?",)
HELD_FIXTURE = ("An invented benchmark asks how many fictional satellites represent the seasons in a hand-drawn atlas.",)
INVENTORY = pin(["synthetic:evaluator-inventory-v1"])
ACTOR = {"id": "producer:curriculum", "role": "producer"}


@dataclass(frozen=True)
class Case:
    slug: str
    question: str
    checks: tuple[tuple, ...]
    held: bool = False
    language: str = "english"
    retention: bool = False


# Answer keys are written as literals. The compiler recomputes them through the pinned checker.
def total(topic: str, a: int, b: int, answer: int) -> tuple:
    return topic, "add_counts", a, b, answer


def limit(topic: str, requested: int, available: int, answer: bool) -> tuple:
    return topic, "fits_capacity", requested, available, answer


def match(topic: str, expected: int, actual: int, answer: bool) -> tuple:
    return topic, "same_revision", expected, actual, answer


CASES = (
    Case("integer-interval", "Translate a signed displacement of minus seven by nineteen units. Return the resulting coordinate.",
         (total("mathematics", -7, 19, 12),), language="mathematics"),
    Case("binary-search", "A binary-search trace predicts position 23 for the first acceptable key. The observed lower bound is 24. Are the indices equal?",
         (match("algorithms", 23, 24, False),), language="python", retention=True),
    Case("ring-buffer", "A ring buffer has room for eighteen additional entries. Decide if a batch containing twelve entries can be enqueued within capacity.",
         (limit("data_structures", 12, 18, True),), language="rust", retention=True),
    Case("python-footer", "A Python iterator yields nine accepted rows; a second iterator yields six. What is the combined row count?",
         (total("python", 9, 6, 15),), language="python", retention=True),
    Case("rust-slice", "Determine whether a Rust slice can copy 33 bytes into a destination with exactly 32 writable bytes.",
         (limit("rust", 33, 32, False),), language="rust", retention=True),
    Case("ml-cohorts", "Two disjoint validation cohorts supply 61 and 17 labeled examples. Calculate the full denominator before estimating accuracy.",
         (total("machine_learning", 61, 17, 78),)),
    Case("neural-channels", "The pinned tensor contract requires 13 channels at the network boundary. A candidate export offers 11. Do the channel identities agree?",
         (match("neural_networks", 13, 11, False),)),
    Case("optimizer-steps", "An optimizer has used 86 steps with a cap of 90. Decide whether the listed used-step count stays within the cap.",
         (limit("optimization", 86, 90, True),)),
    Case("queue-replay", "A replay trace labels its leader term 205. The durable coordinator has term 206. Can the two recorded terms be identified as the same term?",
         (match("distributed_systems", 205, 206, False),), language="rust"),
    Case("residual-cap", "A finite-difference run sets a residual limit of seven micro-units. The absolute residual is nine. Evaluate the tolerance check.",
         (limit("numerical_methods", 9, 7, False),), language="mathematics"),
    Case("security-policy-pin", "The audit used access-policy revision 102; the current release references revision 104. Does the review cover the exact policy revision?",
         (match("defensive_security", 102, 104, False),)),
    Case("checked-buffer", "An input frame declares 51 bytes for its payload. The vetted parser has a 48-byte allocation ceiling. Evaluate the bounds guard.",
         (limit("secure_programming", 51, 48, False),), language="rust"),
    Case("crypto-vector-id", "The approved interoperability fixture names protocol version 31. The recorded library result names version 31. Does this version check pass?",
         (match("cryptography", 31, 31, True),)),
    Case("crypto-suite-compatibility", "A mock verifier advertises algorithm suite identifier 109. The reviewed interoperability record pins suite identifier 108. Decide whether this is exact compatibility evidence.",
         (match("cryptography", 108, 109, False),)),
    Case("encrypt-config-id", "A synthetic encryption configuration specifies profile 41. The artifact manifest supplies profile 40. Compare those identifiers before any use.",
         (match("encryption", 41, 40, False),)),
    Case("key-version", "The retired key descriptor has generation 72 and the pinned active descriptor has generation 73. Determine whether the descriptor generations match.",
         (match("key_management", 73, 72, False),)),
    Case("commitment-artifact", "A commitment test receipt names fixture revision 81. A separate verifier contract expects revision 83. Decide the fixture identity check.",
         (match("commitments", 83, 81, False),)),
    Case("circuit-sum", "An illustrative circuit has one sum gate with operands 13 and 15. What integer output satisfies the stated addition constraint?",
         (total("arithmetic_circuits", 13, 15, 28),), language="mathematics"),
    Case("zk-arity", "The toy proof statement declares 14 public inputs. The local scenario provides 14 public inputs. Check exact arity.",
         (match("zero_knowledge", 14, 14, True),)),
    Case("zkml-gate-budget", "A mock zkML model budget allows 128 gates. A sealed inventory lists 131 gates. Decide whether the model fits the budget.",
         (limit("zkml", 131, 128, False),)),
    Case("proof-build-id", "A verifier records checking statement build 19, while the result claims build 20. Does the available evidence cover the claimed build?",
         (match("verifiable_computation", 20, 19, False),)),
    Case("federation-sample-count", "Two synthetic federated sites each submit an accepted sample count, 52 and 37. Add them for the recorded example total.",
         (total("federated_learning", 52, 37, 89),)),
    Case("aggregation-cohort", "An aggregation receipt tags cohort 53. The round descriptor requires cohort 54. Check whether the receipt answers for the declared cohort.",
         (match("secure_aggregation", 54, 53, False),)),
    Case("privacy-composition", "The toy ledger specifies basic additive composition for releases of two and three epsilon milli-units. Return the composed integer in the same units.",
         (total("differential_privacy", 2, 3, 5),), language="mathematics"),
    Case("federated-rounds", "A planned federated experiment requests 16 optimization rounds. The preregistered limit is 12. Check admission under that cap.",
         (limit("federated_optimization", 16, 12, False),)),
    Case("heap-budget", "A priority-queue insertion would raise occupancy to 27 elements. The chosen heap supports 28 slots. Verify the proposed occupancy.",
         (limit("algorithms", 27, 28, True),), language="python", retention=True),
    Case("map-buckets", "The two disjoint shards of a teaching hash map hold 31 and 22 keys. Return the number of keys across these shards.",
         (total("data_structures", 31, 22, 53),), language="python", retention=True),
    Case("python-schema", "A Python decoder expects message layout number 36. Tests supplied layout 37. Does their fixture exercise the exact requested layout?",
         (match("python", 36, 37, False),), language="python", retention=True),
    Case("rust-build", "One Rust smoke test claims target build 141, and the requested no_std build is 140. Decide whether to attach this run to the requested build.",
         (match("rust", 140, 141, False),), language="rust", retention=True),
    Case("neural-capacity", "An activation trace records a temporary request for 78 elements under a ceiling of 96. Check the activation allocation limit.",
         (limit("neural_networks", 78, 96, True),)),
    Case("optimization-batches", "One optimization epoch traverses 43 ordinary batches and five rehearsal batches. Count the resulting updates when each batch triggers one update.",
         (total("optimization", 43, 5, 48),)),
    Case("fail-closed-expiry", "The evidence snapshot retains ACL epoch 29, and the authorized request is at epoch 33. Is the snapshot epoch current?",
         (match("defensive_security", 33, 29, False),)),
    Case("safe-path-cap", "A file inspector applies a 60-component bound to a normalized fixture path containing 62 components. Does this fixture meet the declared bound?",
         (limit("secure_programming", 62, 60, False),), language="rust"),
    Case("native-release-counter", "A native log snapshot contains 44 validated event slots and 21 quarantined slots. Count slots for storage planning, regardless of eligibility.",
         (total("distributed_systems", 44, 21, 65),), language="rust"),
    Case("math-pair", "The rational reference represents two contributions of minus thirteen and twenty-one at a fixed common scale. Determine their sum at that scale.",
         (total("mathematics", -13, 21, 8),), held=True, language="mathematics"),
    Case("search-budget", "A scripted graph walk requires 94 expansion units, with 91 remaining. Can it complete within the expansion budget?",
         (limit("algorithms", 94, 91, False),), held=True, language="python", retention=True),
    Case("queue-endpoint", "A recorded queue consumer expects message sequence 330; the next available frame carries 331. Test exact sequence continuity.",
         (match("data_structures", 330, 331, False),), held=True, retention=True),
    Case("generator-replay", "A Python generator reads 18 fixture chunks then consumes another 35. How many chunks should its terminal counter report?",
         (total("python", 18, 35, 53),), held=True, language="python", retention=True),
    Case("borrowed-window", "A Rust fixture proposes a 63-element borrow over a 64-element initialized window starting at the same offset. Check the requested length.",
         (limit("rust", 63, 64, True),), held=True, language="rust", retention=True),
    Case("dataloader-identity", "The training configuration pins split catalogue revision 67. A reproduced data loader reports revision 68. Determine exact split agreement.",
         (match("machine_learning", 67, 68, False),), held=True),
    Case("numeric-error-units", "The represented absolute error is 19 fixed-point units. The acceptance tolerance is 24 in those same units. Does the check pass?",
         (limit("numerical_methods", 19, 24, True),), held=True, language="mathematics"),
    Case("encryption-library-pin", "The disabled encryption rehearsal selects wrapper build 52, but its runtime manifest binds wrapper build 56. Are these the same build?",
         (match("encryption", 52, 56, False),), held=True),
    Case("key-rotation-policy", "The rotation test targets generation 192, and restored metadata names generation 191. Confirm whether the generation pin is exact.",
         (match("key_management", 192, 191, False),), held=True),
    Case("commitment-count-bound", "A mock commitment checker allows at most 74 artifact rows. Its catalogue presents 76 rows. Evaluate this fixture admission condition.",
         (limit("commitments", 76, 74, False),), held=True),
    Case("circuit-table-size", "Two nonoverlapping blocks of illustrative circuit rows have 65 and 46 rows. Calculate the combined layout size.",
         (total("arithmetic_circuits", 65, 46, 111),), held=True, language="mathematics"),
    Case("zkml-tensor-id", "The synthetic verifier receipt binds shape profile 71. The model export claims shape profile 70. Compare the profile pins.",
         (match("zkml", 70, 71, False),), held=True),
    Case("federation-submissions", "A federated round accepted 17 updates from one site roster and 22 from a separate roster. Add the receipts from the disjoint rosters.",
         (total("federated_learning", 17, 22, 39),), held=True),
    Case("aggregation-round-pin", "The secure aggregation rehearsal validates round serial 318. The proposed result is for serial 319. Does its verifier evidence cover that round?",
         (match("secure_aggregation", 319, 318, False),), held=True),
    Case("privacy-release-cap", "A privacy review permits eleven release events under the exercise policy. The candidate plan lists fourteen releases. Decide the count check.",
         (limit("differential_privacy", 14, 11, False),), held=True),
    Case("optimization-local-cap", "A federated optimizer permits 15 local iterations before submission. A mock participant recorded exactly 15. Is the cap met?",
         (limit("federated_optimization", 15, 15, True),), held=True),
    Case("native-ml-bounds", "Check whether a Rust inference scratch slice of length 511 fits 512 allocated slots, then check whether the exported tensor revision 41 matches the required revision 42.",
         (limit("rust", 511, 512, True), match("neural_networks", 42, 41, False)), language="rust"),
    Case("proof-policy-binding", "A computation claim cites statement identifier 703 but the trusted checker recorded 702. Compare identifiers and compare the audit epoch 28 against the live ACL epoch 28.",
         (match("verifiable_computation", 703, 702, False), match("defensive_security", 28, 28, True))),
    Case("packing-and-round-budget", "Add batches of seven and nineteen model updates for storage planning; independently decide if scheduling 28 federated rounds fits a limit of 23.",
         (total("data_structures", 7, 19, 26), limit("federated_optimization", 28, 23, False)), language="python"),
    Case("receipts-and-aggregation", "Compare an aggregate receipt tagged batch 508 against authorized batch 509. Determine whether its linked encryption profile 69 is the exact approved profile 69.",
         (match("secure_aggregation", 509, 508, False), match("encryption", 69, 69, True))),
    Case("zkml-cpu-envelope", "Check if a mock zkML proof consumes 59 units under a bound of 58. Separately decide if its worker's requested 302 bytes fit a 320-byte ceiling.",
         (limit("zkml", 59, 58, False), limit("distributed_systems", 302, 320, True))),
    Case("two-phase-privacy", "An abstract privacy ledger uses additive composition of 23 and 18 milli-units. Sum them and compare release plan layout 67 with Python decoder layout 66.",
         (total("differential_privacy", 23, 18, 41), match("python", 66, 67, False)), language="python"),
    Case("model-and-key-rotation", "Decide whether a model run used the intended catalogue tag 239 when its log says 240. Check the rotated-key descriptor generation 88 against current generation 88.",
         (match("machine_learning", 239, 240, False), match("key_management", 88, 88, True))),
    Case("curve-free-proof-boarding", "Compare a synthetic proof's public-input count of 26 with declared count 25. Also verify whether 14 participants satisfy a 17-slot federated roster cap.",
         (match("zero_knowledge", 25, 26, False), limit("federated_learning", 14, 17, True))),
    Case("circuit-buffer-plan", "Combine arithmetic circuit blocks of 79 and 12 rows, and assess if copying a 92-byte encoding into a 90-byte checked destination is allowed.",
         (total("arithmetic_circuits", 79, 12, 91), limit("secure_programming", 92, 90, False)), language="rust"),
    Case("window-retry-trace", "A distributed worker replays term 813 instead of term 812. Compare the term pins and total seven booked slots plus eleven retry slots.",
         (match("distributed_systems", 812, 813, False), total("algorithms", 7, 11, 18))),
    Case("shared-topology-proof", "A graph partition yields two disjoint blocks of 21 and 46 edges. Sum their outputs, then decide whether a verifier running statement 909 covers a request for statement 908.",
         (total("algorithms", 21, 46, 67), match("verifiable_computation", 908, 909, False))),
    Case("federated-metric-contract", "Compare a federated result marked round 419 with requested round 418. Assess whether residual 17 at a fixed scale satisfies the numerical tolerance of 16.",
         (match("federated_learning", 418, 419, False), limit("numerical_methods", 17, 16, False)), language="mathematics"),
    Case("holdout-and-key-family", "A proposed model evaluation loader references holdout 417, with holdout 417 in the sealed study. Check that identity, then check candidate key version 611 against approved version 613.",
         (match("machine_learning", 417, 417, True), match("key_management", 613, 611, False))),
    Case("policy-circuit-shape", "Assess whether exact policy epoch 412 matches a dry-run epoch of 414. Next, verify whether a circuit trace requesting 703 rows meets the 710-row ceiling.",
         (match("defensive_security", 412, 414, False), limit("arithmetic_circuits", 703, 710, True))),
    Case("round-ledger-rollback", "A prototype aggregates submissions labeled segment 781 and the pinned segment is 780. Compare them and determine whether recovery allocating 84 worker slots fits a limit of 81.",
         (match("secure_aggregation", 780, 781, False), limit("distributed_systems", 84, 81, False))),
    Case("train-release-budget", "Two additive privacy entries cost nine and four budget ticks in a one-model study. Sum their costs, then check whether an optimizer with 901 used steps respects a cap of 910.",
         (total("differential_privacy", 9, 4, 13), limit("optimization", 901, 910, True))),
    Case("fixture-count-gate", "Combine thirteen and twenty-six Python-fixture records for the test manifest. Then check if commitment fixture revision 228 matches expected revision 229.",
         (total("python", 13, 26, 39), match("commitments", 229, 228, False)), language="python"),
    Case("quantized-proof-profile", "The proof profile identifies model quantization revision 34, but hardware-independent replay names revision 35. Check equality and verify a queue length of 117 against cap 115.",
         (match("zkml", 34, 35, False), limit("data_structures", 117, 115, False))),
    Case("rust-agg-cardinality", "Judge whether a Rust output buffer can store 177 items in 165 initialized slots. Compare secure aggregation receipt cohort 937 with declared cohort 937.",
         (limit("rust", 177, 165, False), match("secure_aggregation", 937, 937, True)), held=True, language="rust"),
    Case("encrypted-snapshot-lease", "The disabled encryption adapter expects manifest 113 and observes 114. Check that pin and determine whether restoring 43 concurrent snapshots fits the worker limit of 40.",
         (match("encryption", 113, 114, False), limit("distributed_systems", 43, 40, False)), held=True),
    Case("kernel-proof-regression", "A kernel-validation episode produced boot descriptor 190 against target 191. Compare descriptors and sum verifiable-computation ticket batches totaling 87 and 17 separately.",
         (match("distributed_systems", 191, 190, False), total("verifiable_computation", 87, 17, 104)), held=True),
    Case("dataloader-proof-layout", "Compare shape declaration 800 with observed neural export 800, then compare public-input layout 506 against expected layout 504 in a synthetic proof fixture.",
         (match("neural_networks", 800, 800, True), match("zero_knowledge", 504, 506, False)), held=True),
    Case("retry-and-epsilon", "A defensive collector allows five records with missing fresh receipts and found eight. Evaluate that cap then add privacy composition ticks of 32 and 16.",
         (limit("defensive_security", 8, 5, False), total("differential_privacy", 32, 16, 48)), held=True),
    Case("audit-optimization-scope", "The scheduled federated optimizer has budget 290 steps and requests 289. Check the cap and check restricted decoder profile 29 versus approved parser profile 30.",
         (limit("federated_optimization", 289, 290, True), match("secure_programming", 30, 29, False)), held=True),
)

VALIDATION = frozenset({"checked-buffer", "crypto-vector-id", "heap-budget", "native-release-counter",
                        "round-ledger-rollback", "quantized-proof-profile"})


def task_records() -> list[Record]:
    """Build the public fixtures; validation and test sites are declared in advance."""
    records = []
    for case in CASES:
        family = f"synthetic:family-{case.slug}"
        source = {"id": f"synthetic:source-{case.slug}", "revision": "1", "origin": "synthetic_fixture",
                  "artifact": pin({"fixture": case.slug, "question": case.question,
                                   "specification": [list(check[:4]) for check in case.checks]})}
        checks = []
        for topic, recipe, left, right, answer in case.checks:
            one = {"topic": topic, "recipe": recipe, "inputs": [left, right], "answer": answer}
            checks.append({**one, "evidence": evidence_pin(source, one)})
        site = "synthetic:gamma" if case.held else "synthetic:beta" if case.slug in VALIDATION else "synthetic:alpha"
        mixed = len(checks) > 1
        disposition = "reference_only"
        if mixed:
            disposition = "abstain_in_fixture" if any(check["answer"] is False for check in checks) else "eligible_in_fixture"
        records.append(seal(
            kind=TASK, subject_id=f"synthetic:{case.slug}", purpose="synthetic_test", actor=ACTOR, policy_epoch=0,
            created_at=LATE if case.held else EARLY, outcome="NO_DECISION", reasons=["public_synthetic_practice"],
            payload={"schema_version": "1.0.0", "synthetic": True, "family": family, "site": site,
                     "language": case.language, "difficulty": "advanced" if mixed else "introductory" if case.retention
                     else "intermediate", "retention": case.retention, "source": source, "checks": checks, "disposition": disposition,
                     "prompt": f"{PUBLIC_PRACTICE_MARKER} {case.question}",
                     "derived_from": ["synthetic:python-footer"] if case.slug == "fixture-count-gate" else []},
        ))
    return records


def fixture_rights(tasks: list[Record]) -> dict[str, SourceRight]:
    """Synthetic standing-use fixtures for the entire planning window."""
    grants = {}
    for task in tasks:
        name = task["envelope"]["subject"]["id"]
        source = task["payload"]["source"]
        grants[name] = SourceRight(
            source["id"], source["revision"], source["artifact"], digest(task), PRINCIPAL, "fine_tuning",
            pin({"fixture_right": name, "task": digest(task)}), EXPIRY, 0,
        )
    return grants


def fixture_screen(tasks: list[Record], *, public: tuple[str, ...] = PUBLIC,
                   held_fixture: tuple[str, ...] = HELD_FIXTURE, at: str = NOW, policy_epoch: int = 0) -> Record:
    """Rehearse the custody side using only invented prompts. Export the verdict and opaque pins."""
    exposed, exposed_digests = _exposure(public)
    held_marks = [sketch(prompt) for prompt in held_fixture]
    overlap = any(alike(sketch(row["payload"]["prompt"]), known) for row in tasks for known in held_marks)
    ordered = sorted(tasks, key=lambda row: row["envelope"]["subject"]["id"])
    return seal(
        kind=SCREEN, subject_id="synthetic:screening", purpose="synthetic_test",
        actor={"id": "producer:synthetic-custody", "role": "producer"}, policy_epoch=policy_epoch, created_at=at,
        outcome="NO_DECISION", reasons=["synthetic_inventory"],
        payload={"schema_version": "1.0.0", "synthetic": True, "candidate": pin([digest(row) for row in ordered]),
                 "public": pin([list(exposed_digests), [list(marks) for marks in exposed]]), "inventory": INVENTORY,
                 "result": "overlap" if overlap else "clear", "expires_at": EXPIRY},
    )


def inputs(tasks: list[Record]) -> dict[str, Any]:
    screen = fixture_screen(tasks)
    folder = Path(__file__).resolve().parent
    code = pin({path: sha256((folder / path).read_bytes())
                for path in ("catalogue.py", "compiler.py", "synthetic.py", "../dataset.py", "../split.py")})
    return {
        "rights": fixture_rights(tasks), "principal": PRINCIPAL, "sites": SITES, "public_prompts": PUBLIC,
        "screening": screen, "expected_screening": digest(screen), "current_inventory": INVENTORY,
        "preprocessing_code": code, "seed": SEED,
        "cutoff": CUTOFF, "now": NOW, "until": UNTIL, "policy_epoch": 0,
    }


def rehearse() -> dict[str, Any]:
    tasks = task_records()
    compiled = compile_curriculum(NAME, tasks, **inputs(tasks))
    revised, effect = record_withdrawal(
        compiled, source="synthetic:source-python-footer", at="2030-07-02T00:00:00Z",
        decision=pin("synthetic:withdrawal-1"), policy_epoch=1,
        adapters={"synthetic:draft-adapter": {"items": ["synthetic:fixture-count-gate"], "parent": None}},
    )
    return {"card": compiled.card, "withdrawal": {"dataset": digest(revised), **effect}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(canonical(rehearse()).decode("utf-8"))


if __name__ == "__main__":
    main()
