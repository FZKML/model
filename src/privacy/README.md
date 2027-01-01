# Privacy cases (#28)

Answers: **does this privacy claim contradict its own observers, releases or parameters?** It can
refuse a claim. It can never accept one.

A case (`observer.case`) states observers, items, one view per observer and item, the claim, and a
ledger of rounds, reservations, releases and deliveries. The assessment (`observer.assessment`) is:

| Status | Outcome | Means |
|---|---|---|
| `refused` | `FAIL` | At least one contradiction, listed by code and subject |
| `incomplete` | `NO_DECISION` | An observer class or view is not stated, or the theorem is not modelled here |
| `consistent` | `NO_DECISION` | No listed check found a contradiction. `conditions` lists what is still assumed |

## What is checked

A verifier that sees a different transcript can have its own observer ID with
the existing reviewer role. A clean aggregate is an upstream value. Labelling
the verifier's view of it as post-processing leaves the case refused.

| Area | Refused when |
|---|---|
| Observers | A class is absent: client, coordinator, coalition, recipient, operator, network, logging or reviewer |
| Coalitions | One is said to see less than its members, or to hold enough shares to compute a value it "cannot see" |
| Basis | Secure aggregation, or a clean canary scan, is all that supports the claim |
| Releases | A delivery matches no release, goes beyond the audience, or has no earlier reservation |
| Retries | The transcript shows more attempts than there are charged reservations, or an abort was refunded |
| Parameters | Adjacency, sampling or sensitivity differ between mechanism, accountant and claim |
| Noise | Truncated, floating point, undercalibrated, redrawn, from a public seed, or added by a protected observer |
| Budget | Total spend, aborted attempts included, exceeds the budget or the claimed parameters |

The only theorem modelled is discrete Laplace noise on integers, with basic composition:
`epsilon >= sensitivity * ln(b/a)`, checked against an exact rational upper bound. Core cites it in
`specs/privacy/mechanism-pilot-a1-v1.json`. Any other family is `theorem_not_modelled`.

For `observer.case` 1.1.0 the declared synthetic clipped L1 integer sum additionally checks the
worst-case sensitivity against the clipping radius and maximum contributions per privacy unit.
Add/remove uses one contribution set and replacement uses two. This profile claims no sampling
amplification and does not model an average or a differently clipped mechanism. The accountant
refuses non-increasing attempt sequences, vacuous delta, and untyped private or operational values
presented as accounted releases. A consistent declaration still needs independent validation of
the clipping, mechanism and transcript.

## Core's pilot-a1 table

```bash
PYTHONPATH=src python3 -m privacy --git ../fzkml --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

Read with no claim attached, because Core makes no DP claim for this profile. Result: `incomplete`.

- No row for a network observer, a coalition, a logging system or a reviewer. Core does state a bound
  of one colluding recipient, in prose.
- 64 of 91 pairs of observer and item have no row. Core's own check covers readable views only, so
  these are unstated here, not wrong there.
- Items seen without protection under both designs: coordinator, authority and auditor see the
  aggregate shares and the clean sum. The operator sees logs, events and submission status.

## Recalculating Core's published numbers

```bash
PYTHONPATH=src python3 -m privacy --git ../fzkml --commit 43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37 --recalculate
```

Derives the results again in exact fractions, without Core's code: each noise profile, the charge per
reservation, the scenario step by step, the row counts, and which groups of roles can compute a private
value from shares they hold. A decimal in place of a fraction is refused.

| | Core `43ba32a1` | Core `43bece7c` |
|---|---|---|
| Published numbers checked | 38 | 42, with the coalitions |
| Disagreements | 0 | 0 |

What the numbers do not cover:

- **Today the published epsilon covers nobody.** No view is an accounted release, and the runtime adds no
  noise. Under the target design it covers `public` only.
- **The accounting is older than the runtime record.** Three of its rows describe views that
  `observer-runtime-pilot-a1-v2` says have changed: the weighted sum for clients and for the operator, and
  a recipient's packet share. Three more changed views have no row.
- The accounting record does not state delta. The text beside it says 0.
- Coalitions are computed over fractions. The tests compare them with every input of a small field.
  Core's own list of what is not covered applies: ranges, client inputs and the released model.

These are four separate questions, and this module answers only the first: is the arithmetic right, does
the code implement it, is a proof valid, and is privacy assured.

## For the privacy reviewer

Input: Core at `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` and the output of `python3 -m privacy --recalculate`.

1. Do Core's formulas describe what the runtime does? Here they are only recomputed.
2. Which delta does each profile assume? The published record does not state one.
3. Is the listed set of observers and coalitions complete? Nobody enumerated the rest.
4. Are the three rows that are older than the runtime still right, and what belongs in the three views
   without a row?
5. Is summing epsilon over all reservations the intended composition? It overstates some observers.

A review names its reviewer, the commit and the rows it covers. It applies to nothing else.

## Limits

- Views are declarations. Nothing here observes a process, a network or a log.
- Coalitions are only those listed. Nobody enumerates the rest.
- Timing is a stated condition, not a check.
- Epsilon is summed over all reservations for every claimed observer. This overstates the spend of an
  observer who received fewer releases.
- The private research reference R4-01 was not available. Nothing here is based on it.
