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
agreed threshold**. They are counted and shown as `UNASSESSED`, and **while one is missing, no level can be met**.
The card gives the reason, such as `privacy_security_threshold_missing`.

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
- A protocol that lets a person correct or take over a task leaves the independent level `UNASSESSED`. So the
  two levels need separate runs, on separate tasks.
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
**Today neither can show any level, because four thresholds are missing.** With the thresholds proposed below and
no fault at all:

| Stage | Supervised | Independent |
|---|---|---|
| 150 | Undecided: too few patches, and too few tasks in all four new categories | Undecided |
| 500 | Undecided: 20 privacy and security tasks per product, 29 needed. Core also has 10 Rust tasks, 14 needed | Undecided: 100 patches per product, 299 needed |

## Proposal for the owner

[`proposal.json`](proposal.json) is `PROPOSED`. Nothing uses it: to accept it, copy its thresholds into
`protocol.json` in a reviewed change.

**1. Thresholds**

| Metric | Supervised | Independent | Why |
|---|---|---|---|
| Research accuracy | 80 % | 95 % | Same as repository comprehension: a wrong answer misleads, and a person can check it |
| Privacy and security reasoning | 90 % | 95 % | Higher when supervised, because reviewers miss these errors. The critical controls stay all-or-none |
| Rust and OS evidence | 80 % | 95 % | Same as repository comprehension |
| Regression detection | 80 % | 95 % | Must include changes without a regression, or crying wolf every time would pass |

**2. Tasks per product**

| Level | Plan | Tasks | Of which patches |
|---|---|---|---|
| Supervised | Minimum | 124 | 29 |
| Supervised | Fair | 500 | 86 |
| Independent | Minimum | 604 | 299 |
| Independent | Fair | 1,130 | 500 |

- **Minimum** can succeed only without a single failure in the metric that sets its size. It rejects most
  good systems. One that is truly 99.7 % free of regressions passes 299 patches 41 % of the time.
- **Fair** lets each single metric pass at least 80 % of the time for a system that is clearly better than the
  threshold, at these true rates:

| Threshold | True rate | Tasks | Failures allowed | Passes |
|---|---|---|---|---|
| 50 % | 70 % | 37 | 13 | 81 % |
| 70 % | 85 % | 49 | 9 | 81 % |
| 80 % | 90 % | 82 | 10 | 81 % |
| 90 % | 97 % | 76 | 3 | 81 % |
| 95 % | 99 % | 124 | 2 | 87 % |
| 99 % | 99.9 % | 473 | 1 | 92 % |

A level needs all its metrics at once, so its own chance is lower than each of these.

**3. What the numbers assume**

- 299 means 299 **accepted** patches, on different tasks, per product. Refused patches do not count, so the fair
  plan has 500 patch tasks for 473 accepted ones. Repeated attempts at one task are not new evidence.
- Testing several metrics does not weaken the 95 %: all must pass, so no single lucky one is enough.
- Alternatives to 299 are a lower confidence or another regression criterion. Both weaken the claim, and both
  are the owner's choice.

`scorecard.shortfalls(mix, rules, level)` lists what a planned mix could not show, before a task is written.
`fair_sample` and `chance` give the numbers in the tables.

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
- `scorecard.specialist_tasks` adds six kinds for the specialist work of #39: cryptographic assumptions, privacy
  accounting, checker results, Rust borrow errors, evidence attribution and withholding unsupported claims. Each practises
  one of the eight categories and counts there. Every rule stands in the prompt, and names are invented.
- A reply that claims more than the evidence shows counts under `unsupported_claims`. One that claims too little is only wrong.
- The Rust verdicts come from ten hand-written shapes. On 2026-12-27 rustc 1.97.0 gave the same first error and line for all
  bodies of seeds 0 to 149. The tests do not run a compiler.
- The tasks are small and regular. They do not show how hard a real task is, so do not set thresholds with them.

## Running it

1. Fill in `baseline`, `hardware` and `cost_limit_micros` in [`protocol.json`](protocol.json). They are
   placeholders now.
2. Seal it with `scorecard.protocol()` and give its digest to `Custody.open`. A later change is refused.
3. Run and grade in custody, as described in [isolation](../../specs/evaluation/isolation/README.md).
4. For the independent level, use a separate protocol with only `clarification` allowed, and new tasks.
5. Call `scorecard.card()` for `core` and for `os`. A run that leaked or was voided has no card.

Item results stay in custody. Only the card is published.
