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
- An implicit contradiction from a failed run must apply to the same subject, revision, predicate
  and property, with inputs inside the stated range and no additional assumption. A failed rerun
  also has to match the original method before it can affect the claims that depended on it.
- A failed case can contradict a universal claim. Contradicting an existence claim requires
  evidence covering its full range. An opposing proposition needs grounded support or a live,
  directly linked literature statement that matches its scope and assumptions. An ungrounded
  ring or out-of-scope supporting edge cannot contest a claim. The explanation gives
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

## Reading papers

`papers.load_papers(catalogue, read, recorded_by=…)` gives nodes and edges for a [literature
catalogue](../../docs/research/literature/README.md) of version 1.2.0. They can stand in one graph with runs and
reviews, and four things stay apart:

| Node | Is | Can be supported by |
|---|---|---|
| `result:` | What a paper claims, about its own model | A proof or analysis that somebody records here. Never by the paper |
| `assertion:` | That some code does what the paper describes. Property `conformance` only | Tests or a proof about that code |
| Observation, added by others | What was measured here | |
| `reproduction`, added by others | A rerun of such a run | |

A dispute contests the result. A withdrawn source takes every result down that relies on it. An assumption
that the code violates contests the assertion. A changed file ends it. A replication that a paper reports is
that paper's statement and not a `reproduction` here. A `limitation` says how the source showed its result.

## From claim to code

```bash
PYTHONPATH=src python3 -m claim_graph --git ../fzkml --now 2026-12-25T00:00:00Z \
  --commit 43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37 [CLAIM]
```

`traceability` lists for each claim its evidence and why each piece does or does not count, the code,
specification and fixtures behind it, whether those changed since they were cited, and the gaps. At
that commit Core publishes 23 claims. 18 have no recorded run and no recorded implementation, and no
cited file changed. A complete row is a map. `assess` says whether the claim is supported.

## Signatures

Reviews are authenticated by the HMAC stand-in of #5: whoever can check a review can forge one. Every
decision accepted that way says so in its `limitations`, and `accept(require_qualified=True)` refuses
it with `signature_not_qualified`. Set that wherever a decision leaves synthetic use.

`attestation.py` is where an approved public-key signature goes. It contains no cryptography.

| Part | Does |
|---|---|
| `Suite` | Adapter to somebody else's reviewed library. It can verify and cannot sign |
| `message` | The exact bytes to sign. They name the suite, the key and the record digest |
| `probe` | Runs published vectors and mutations of them against a suite |
| `qualification` | Seals the state of all requirements below. Always `NO_DECISION` |
| `AttestedAuthority` | Replaces the stand-in, with every other rule of #5 unchanged |

`AttestedAuthority` opens only when all requirements are `met` with evidence, and the digest of that
exact record is in the deployment's own configuration. Revoking the record stops every key at once.

| Requirement | Who can meet it |
|---|---|
| `standard_named`, `implementation_pinned` | Owner picks. Core already uses strict Ed25519 (`ed25519-dalek`) |
| `dependency_admitted` | Acquisition (#10) and the dependency rules in CONTRIBUTING.md |
| `asymmetric`, `vectors_accepted`, `mutations_refused` | `probe` and a reader of the adapter |
| `encodings_canonical` | Vectors for unreduced scalars and small-order keys, as Core has |
| `signer_separated`, `key_ceremony_recorded`, `rotation_and_revocation_rehearsed` | Operators |
| `side_channels_assessed`, `independent_review` | A qualified reviewer who wrote none of it |

None is met today. A trial outside this repository shows why the list is needed: an adapter around the
Python package `cryptography` 50.0.1 passed the RFC 8032 vectors, all mutations and the unreduced
scalars, and still accepted a forged signature under the identity key. Core's strict check refuses it.
That package would need an extra check, or another library.

## Limits

- Matching is exact. It does not know that two predicates mean the same thing.
- Values are integers or identifiers. There are no ranges.
- One graph holds at most 20,000 nodes, and one record 1 MiB.
- Reviewer qualification beyond independence belongs to #6.
