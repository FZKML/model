# Arithmetic and proof conformance (#29)

Answers: **on which named questions did this implementation give the expected answer?**

| Axis | Can be | Evidence |
|---|---|---|
| `arithmetic` | `agrees`, `disagrees`, `incomplete`, `no_evidence`, `not_comparable` | Rounding and evaluation cases |
| `serialization` | the same | Bytes, refusals, field encoding and public input order |
| `proof_verification` | the same | Receipts from a verifier that ran elsewhere |
| `protocol_security` | only `not_assessed` | Nothing here speaks to it |
| `independent_review` | only `not_obtained` | Belongs to #6 and #24 |

The axes never combine. A report is `FAIL` if any axis disagrees, otherwise `NO_DECISION`.

## Supplying a run

An implementation answers a `conformance.suite` with a `conformance.run`: one outcome per case, and
the exact contract, revision, library lock, toolchain, flags and target. Grade it with
`grade(suite, run, at=…)`. Native results (Rust, OS verifier) arrive this way. Nothing here builds or
runs product code.

- A different contract digest, version or parameter, or an older suite: `not_comparable`.
- A case without an answer is counted as `not_run`. A mandatory one keeps the axis `incomplete`.
- Answers supplied by the implementation under test are excluded, as are disputed answers.
- A receipt counts only if its revision, contract, relation and key equal the run's and it has not
  expired. Its public inputs must match in order, not just as a set.
- Refusals are compared as refusals. Core's entry points use different codes on purpose.

## Result on Core's public vectors

```bash
PYTHONPATH=src:benchmarks python3 -m conformance --git ../fzkml \
  --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

`reading.py` answers the contract a third way, in plain integers.

| Suite | Arithmetic | Serialization | Proof verification |
|---|---|---|---|
| Cases checkable by hand | 17 of 17 agree | 14 of 14 agree | 0 of 1 run |
| `numeric-v1` and `numeric-v1-edges` | 268 of 268 agree | 31 of 31 agree | no cases |

This compares two readings of one contract. It says nothing about the Rust code, which was not run.

## Limits

- `reading.py` and the hand cases have the same author. The published vectors come from Core's own
  reference. A domain reviewer still has to check the mandatory cases, and each rounding case states
  why its answer is right.
- Only `fzknum` is covered.
- The private research reference R4-02 was not available. Nothing here is based on it.
