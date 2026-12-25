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

## Limits

- Views are declarations. Nothing here observes a process, a network or a log.
- Coalitions are only those listed. Nobody enumerates the rest.
- Timing is a stated condition, not a check.
- Epsilon is summed over all reservations for every claimed observer. This overstates the spend of an
  observer who received fewer releases.
- The private research reference R4-01 was not available. Nothing here is based on it.
