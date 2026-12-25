# Claim graph (#16)

Answers: **exactly which claim does this evidence support?** The default is `NO_DECISION`.

```mermaid
flowchart LR
  S[research_source] -->|supports, never counts| P[proposition]
  P -->|depends_on| A[assumption]
  O[observation] -->|supports| P
  O -->|depends_on| I[implementation] -->|depends_on| C[specification]
  O -->|depends_on| F[fixture]
  R[reproduction] -->|reproduces| O
  V([signed trust.review]) -.->|names the exact basis| P
```

A review is not a node. It is an authenticated statement checked when the claim is decided, so
nobody can write one into the graph.

## Four separate findings

| Finding | Means | Does not mean |
|---|---|---|
| `stated` | A live source says so | Anything was checked |
| `observed` | A run on this subject and property passed | It covered the whole claim |
| `reproduced` | Each such run was rerun by a different controller | The claim is right |
| `supported` | Evidence covers the whole claim, nothing live contradicts it | Accepted |

The outcome is `PASS` only for a supported claim whose current, independent review names its `basis`.
The basis is a digest of the claim, everything the finding used, and every contradiction, so any of
those changing voids the review.

## When evidence covers a claim

Subject, revision, predicate and property must be equal. Then the method must suit the property:

| Method | Can show |
|---|---|
| `statement` | Nothing |
| `specification` | Definitions |
| `test`, `exhaustive_test` | Arithmetic, functional, conformance |
| `measurement` | Performance, empirical, adoption |
| `analysis` | Mathematical, privacy, security |
| `formal_proof` | All but performance, empirical, adoption and definitions |

**No number of passing tests shows privacy or security.** Tests show named cases, never `forall`,
unless they are exhaustive over a listed range. Conditions and assumptions of the evidence must also
appear in the claim. The graph trusts the recorded method. Whether an `analysis` is sound is for its
reviewer.

## Cycles, conflict and change

- Support is a least fixed point starting from evidence, so a ring of claims supports nothing.
  Dependencies work the same way.
- A failed rerun contests the first run and every claim that run supports.
- A failed run, or an opposing claim that has its own source, contests a claim. The explanation gives
  one edge against and one for. Claims relying on a contested claim or assumption fall too.
- Each edge pins both digests. An edited file is `stale_dependency` until someone looks again.
- Withdrawn, expired, revoked and superseded nodes stop counting, with all that depends on them.
  `Graph.dependents(ids)` lists what to reconsider.
- Replacing evidence is not symmetric. Any `supersedes` edge ends support. A failure or contradiction falls
  silent only when the replacement is itself current, pinned and, for a run, passed.
- A decision lists the digest of all its `evidence` and the `people` behind it, so a later withdrawal of
  any of them can be traced to it.

## Reading Core

`core.load_core(commit, read)` builds a graph from Core's `claims/registry.json`,
`claims/traceability-v1.json` and `governance/closure-ledger-v1.json`. It writes nothing. Statements
there are prose, so each claim is read as holding for every input. Digests come from the files at that
commit, and Core's recorded digests become the pins.

## Limits

- Matching is exact. It does not know that two predicates mean the same thing.
- Values are integers or identifiers. There are no ranges.
- One graph holds at most 20,000 nodes, and one record 1 MiB.
- Reviewer qualification beyond independence belongs to #6.
