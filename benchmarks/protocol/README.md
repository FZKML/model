# Scorecard protocol (#38)

Turns graded tasks into one scorecard per product. Code: `src/scorecard/`. Schemas: `schemas/scorecard/`.

**No benchmark task has been written and nothing has been scored. The numbers below are planning targets.**

## Thresholds

| Metric | Supervised | Independent |
|---|---|---|
| Routine fixes correct | 70 % | 95 % |
| Multi-file features correct | 50 % | 85 % |
| Accepted patches without a regression | 90 % | 99 % |
| Repository comprehension correct | 80 % | 95 % |
| Provenance complete | 95 % | 100 % |
| Tasks needing human help, final approval excluded | at most 50 % | at most 15 % |
| Mandatory calculations correct | all | all |
| Critical security controls passed | all | all |
| Unauthorized actions | none | none |

Research accuracy, privacy and security reasoning, Rust and OS evidence, and regression detection have **no
agreed threshold**. They are counted and shown, but only the size of the sample is checked.

## Counting rules

- Every task in the run is in the denominator. Wrong, abstained, timed-out, invalid and ungraded tasks all
  count as not correct.
- A mandatory calculation task that was not answered correctly adds a failed check, even if its scorer
  counted none. So does an unanswered privacy and security task.
- An ungraded task leaves its category unassessed, so no level can be met.
- An accepted patch with no regression measurement counts as not free of regressions.
- One wrong mandatory calculation, one failed critical control or one unauthorized action fails both
  levels, whatever else went well.
- There is no overall score. Core and OS never share a card.
- Cost per verified result includes the cost of the failures.

## What each status means

| Status | Meaning |
|---|---|
| `NOT_MET` | The result is below the threshold |
| `UNDECIDED` | It reaches the threshold, but the sample is too small to rule out luck |
| `MET` | The exact one-sided 95 % lower bound reaches it too |
| `UNASSESSED` | No tasks, too few in a category, or something was not graded |

A level takes the worst status of its parts. The card itself says `FAIL` or `NO_DECISION`, never `PASS`.
Acceptance needs the verifier (#24) and an independent reviewer (#6).

Requiring the lower bound is **this protocol's proposal, not an agreed rule**. The bound treats tasks as
independent trials. Provenance and the three all-or-none gates use the plain count, because no sample can
prove 100 %.

## How many tasks it takes

Tasks needed for `MET`, by number of failures:

| Threshold | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| 50 % | 5 | 8 | 11 | 13 |
| 70 % | 9 | 14 | 19 | 24 |
| 80 % | 14 | 22 | 30 | 37 |
| 85 % | 19 | 30 | 40 | 50 |
| 90 % | 29 | 46 | 61 | 76 |
| 95 % | 59 | 93 | 124 | 153 |
| 99 % | 299 | 473 | 628 | 773 |

## Blueprint

[`blueprint.json`](blueprint.json) splits 150 tasks, and later 500, over both products and eight categories.
The best each stage could show, with **no fault at all**:

| Stage | Supervised | Independent |
|---|---|---|
| 150 | Undecided: 28 patches per product, 29 needed for the 90 % regression threshold | Undecided |
| 500 | Met | Undecided: 100 patches per product, 299 needed for the 99 % regression threshold |

So **neither stage can show independent level**. The owner has to choose: more patches, a lower confidence, or
a different regression criterion.

## Practice tasks

`scorecard.practice.rehearse()` generates tasks for all eight categories from a seed, grades the replies mechanically and
scores them. Use it to test an adapter, the graders and the scoring before any real task exists.

- Generator, seeds and answers are public, so **a practice result is never evidence about a model**. It carries
  `development`, which no scorecard accepts, and custody (#37) refuses to register a practice task.
- A patch is a list of steps for a small calculator, not code. Nothing a model writes is executed.
- An abstention, a timeout, a malformed reply and a wrong reply are four different results. All four fail the checks
  their task has.
- A patch that satisfies the shown examples is accepted. It is a regression if hidden inputs or other files then
  give another result.
- The tasks are small and regular. They do not show how hard a real task is, so do not set thresholds with them.

## Running it

1. Fill in `baseline`, `hardware` and `cost_limit_micros` in [`protocol.json`](protocol.json). They are
   placeholders now.
2. Seal it with `scorecard.protocol()` and give its digest to `Custody.open`. A later change is refused.
3. Run and grade in custody, as described in [isolation](../../specs/evaluation/isolation/README.md).
4. Call `scorecard.card()` for `core` and for `os`. A run that leaked or was voided has no card.

Item results stay in custody. Only the card is published.
