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

## Four assessments

Every report also answers four questions, each with what it rests on and what it does not show:

| Question | Can be |
|---|---|
| `mathematical_correctness` | `cross_checked` if every expected answer has two suppliers, `single_source`, `contradicted`, `no_evidence` |
| `implementation_conformance` | `agrees_on_cases`, `disagrees`, `incomplete`, `no_evidence`, `not_comparable` |
| `proof_validity` | At best `reported_elsewhere`: receipts from a verifier that did not run here |
| `privacy_assurance` | Only `not_assessed` |

No answer is built from another. A wrong implementation leaves the mathematics untouched, and a verified
proof says nothing about who sees which value.

## Aggregation

`aggregation.py` reads Core's protected aggregation contract: two shares to a field element, that element
to the weighted sum, the sum to a rounded model, and every range check between. The named cases include
a sum that wrapped below zero, a value whose low 64 bits look valid, an unreduced share, one share used
twice, and a model that the next round could not start from.

Core also publishes a digest of three full tables. The reading computes the same tables, so agreement
covers every row.

## Comparing recorded verification costs

`conformance.cost.verification_cost` prepares a local versioned manifest from a
sealed suite and run and a bounded sequence of timing samples in nanoseconds.
It uses the existing conformance grade to require current, agreeing verification
evidence. The workload digest pins the exact suite and named case, proof system,
relation and key, ordered public inputs, proof artifact, target, environment and
timing protocol. Compare timing summaries only within an equal workload digest.

The manifest retains the run and report digests, verifier build and configuration,
raw samples, and nearest-rank p50 and p95. The timing caller supplies the samples
and exact bytes of its synthetic proof, host record and timing protocol. A live
runner would have to attest those inputs separately. The current manifest is
for recorded verification costs. Proving costs need a separate operation and
an exact prover workload, including its inputs and measurement boundaries.

## Supplying a run

An implementation answers a `conformance.suite` with a `conformance.run`: one outcome per case, and
the exact contract, revision, library lock, toolchain, flags and target. Grade it with
`grade(suite, run, at=…)`. Native results (Rust, OS verifier) arrive this way. Nothing here builds or
runs product code.

- A different contract digest, version or parameter, or an older suite: `not_comparable`.
- A case without an answer is counted as `not_run`. A mandatory one keeps the axis `incomplete`.
- Answers supplied by the implementation under test are excluded, as are disputed answers.
  Supplier labels that name the same artifact count as one input in the mathematical assessment.
  Unpinned hand calculations collectively count as one input of unknown provenance. Disagreement
  remains visible even when the expected answers use aliases of the same artifact.
- A sealed report uses only suite and run records dated at or before its decision time.
- A receipt counts only if its revision, contract, relation and key equal the run's and it has not
  expired. Its public inputs must match in order, not just as a set.
- Refusals are compared as refusals. Core's entry points use different codes on purpose.

## Result on Core's public vectors

```bash
PYTHONPATH=src:benchmarks python3 -m conformance --git ../fzkml \
  --commit 43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37
```

`reading.py` answers the contract a third way, in plain integers.

| Suite | Arithmetic | Serialization | Proof verification |
|---|---|---|---|
| Cases checkable by hand | 17 of 17 agree | 14 of 14 agree | 0 of 1 run |
| `numeric-v1` and `numeric-v1-edges` | 268 of 268 agree | 31 of 31 agree | no cases |
| Aggregation, checkable by hand | 24 of 24 agree | no cases | no cases |
| Aggregation, published | 8 of 8 agree | no cases | no cases |

The published aggregation cases are the local update for all 274,625 inputs, the rounding of every sum
that can occur, the decoding of every accepted sum under all 64 weight vectors, four stated rounds, and
the most that one changed record can move the sum (200) and the model (34).

This compares two readings of one contract. It says nothing about the Rust code, which was not run.

## For the arithmetic reviewer

Input: Core at `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37`, `reading.py`, `aggregation.py` and the hand cases.

1. Read the contract first and write down the answers for the ties, limits and wrapped sums. Then compare
   them with the hand cases. Both calculations here come from one author.
2. Is the assumed BabyJubJub subgroup size the one that Core's code uses? The contract does not say.
3. Can a wrapped sum decode to a valid value within the registered number of clients?
4. Which operation without cases here matters most? Commitments, signatures and proofs have none.
5. A run of Core's own binary is still missing. It needs an approved worker, and `answer(...)` defines
   the format it would supply.

## Limits

- `reading.py` and the hand cases have the same author. The published vectors come from Core's own
  reference. A domain reviewer still has to check the mandatory cases, and each rounding case states
  why its answer is right.
- Only `fzknum` and the protected aggregation contract are covered. Commitments, signatures and proofs are
  not.
- The aggregation contract names the BabyJubJub scalar field and does not state its size. The size used is
  the standard one.
- The private research reference R4-02 was not available. Nothing here is based on it.
