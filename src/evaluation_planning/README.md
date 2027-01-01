# Evaluation planning (#172)

Says what a planned set of tasks could show, before anyone writes a task. **It scores nothing, sees no task or answer, and grants
nothing.** Its record always says so. The scoring itself is in `src/scorecard/` (#38).

## What the owner has to decide

**Are these 12 thresholds right?** Four are in the protocol of #38 as proposals already. Four more, for formal methods, are new here. The
other four in the table are decided by the protocol, for comparison. Accepting them is a reviewed change to
`benchmarks/protocol/protocol.json`. This module never makes it.

| Metric | Supervised | Independent | Status |
|---|---|---|---|
| Repository comprehension | 80 % | 95 % | In the protocol |
| Routine fixes, larger features | 70 %, 50 % | 95 %, 85 % | In the protocol |
| Patches without regression | 90 % | 99 % | In the protocol |
| Research accuracy | 80 % | 95 % | Proposed in #38 |
| Privacy and security | 90 % | 95 % | Proposed in #38 |
| Rust and OS evidence | 80 % | 95 % | Proposed in #38 |
| Regression detection | 80 % | 95 % | Proposed in #38 |
| Formal: is the checked statement the claimed one? | 80 % | 95 % | **New proposal** |
| Formal: are all assumptions named? | 90 % | 95 % | **New proposal** |
| Formal: does the statement match the code? | 80 % | 95 % | **New proposal** |
| Formal: is an unsupported claim refused? | 90 % | 95 % | **New proposal** |

The two higher ones are the errors that reviewers miss most easily. That is a judgement, not a measurement.

**Critical controls, unauthorized actions and mandatory calculations have no percentage.** One failure ends the level, however good the rest is.

## What it costs

Independent task families, **for each product**, without mandatory calculations:

| Failures allowed in each metric | Supervised | Independent |
|---|---|---|
| 0 | 200 | 830 |
| 1 | 316 | 1,310 |
| 2 | 424 | 1,744 |
| 3 | 526 | 2,150 |

Without formal methods, the first row is the 124 and 604 of #38 less its ten calculations. A plan for 0 failures rejects most good systems.

What a smaller budget buys, for one product at the supervised level. **The targets stay the same.** Whole metrics only, the cheapest first:

| Families | Supervised | Independent |
|---|---|---|
| 150 | 9 of 11 metrics, 50 families short of the level | 3 of 11 metrics, 680 short |
| 200 | The level, if nothing fails | 4 of 11 metrics, 630 short |
| 500 | The level, with two failures in each metric | 9 of 11 metrics, 330 short |
| 830 | The level, with three failures | The level, if nothing fails |

**A claim for one capability** needs its own families: what another capability did under the same metric does not count. For all eleven that is
302 supervised and 1,081 independent families for each product. The assignment of metrics to capabilities is a proposal as well.

Suggested stages, each useful alone:

1. Decide the thresholds. Until then no number of tasks shows a level.
2. Write the supervised set for one product: 316 families.
3. Look at the result before paying for the other product or for the independent set.

## What the evaluator has to do

- Write tasks outside engineering, and keep the answers in the custody of #37. Give this planner **counts only**.
- State the families honestly. Tasks that share a template, a change or an idea are one family. The planner cannot check that.
- After a run, count with `collapse`: a family is good only if every task in it is.

## Comparing two arms

`paired` gives both arms the same families and applies an exact sign test. Only families where the arms differ say anything.

| The better arm wins, of those that differ | Candidates | Differing families needed | Losses allowed | Families, if 30 % differ | If 10 % differ |
|---|---|---|---|---|---|
| 90 % | 1 | 8 | 1 | 27 | 80 |
| 80 % | 1 | 18 | 5 | 60 | 180 |
| 70 % | 1 | 37 | 13 | 124 | 370 |
| 60 % | 1 | 158 | 68 | 527 | 1,580 |
| 90 % | 4 | 13 | 2 | 44 | 130 |
| 80 % | 4 | 24 | 6 | 80 | 240 |
| 70 % | 4 | 58 | 20 | 194 | 580 |
| 60 % | 4 | 240 | 102 | 800 | 2,400 |

- **Several candidates against one baseline share the allowed error**, or one of them would soon win by luck. The study of #171 has four.
  The rule is the one of #39 (`routing.compare`), applied to families.
- At these numbers the better arm is recognized at least 80 % of the time. The family counts are averages, so plan some more.
- Write both assumptions down before the run. A verdict is `candidate_better`, `baseline_better`, `not_shown` or `open`.
- Looking again and again until a result appears breaks the 95 %. Fix the number first, and test once.
- "Better" is not "good enough". The thresholds still decide on a level.

## Counting

- `account` keeps abstentions, empty results and open grades in the denominator. The rate among answers is shown apart, with its coverage.
- `interval` gives exact bounds. Each holds with 95 % alone, and both together with 90 %.

## Use

```python
from evaluation_planning import allocate, assess

report = assess(cells, budget_tasks=300, minutes_per_task=20)
```

A cell is `{product, metric, capability, source, families, tasks}`.

| State of a metric | Meaning |
|---|---|
| `threshold_missing` | Nobody proposed a threshold |
| `empty`, `underpowered` | No plan, or too few families even without a failure |
| `only_without_failure` | Enough only if nothing fails |
| `possible` | One failure is allowed too |

| State of a level | Meaning |
|---|---|
| `cannot_be_shown` | At least one metric is short |
| `threshold_not_accepted` | Enough families, but a threshold is only proposed |
| `can_be_shown` | Every threshold is decided and every metric has enough. **It says nothing about the result** |

- Core and OS are never added up. Practice tasks and exposed tasks are listed and never count.
- A plan over budget is marked `within: false`. No target gets lower.

## What a plan was made for

`bind(assessment, protocol, commitment=…, run=…, trial=…)` seals which records a plan belongs to, **by digest only**: the scorecard
protocol (#38), the readiness requirements (#43), the evaluator's task set and run (#37), and a routing or replay plan (#39, #146).

| Refused | Code |
|---|---|
| The plan rests on other thresholds than the protocol, or calls a proposal decided. The run or the trial plan names another protocol | `protocol_mismatch` |
| The task set has another number of tasks than the plan has fresh ones | `task_count_differs` |
| The run used another task set | `commitment_mismatch` |
| **The plan was made after the run began** | `planned_after_the_run` |

What does not exist yet is listed under `missing`, and thresholds that nobody accepted are named. The evaluator makes the binding,
because the run record is private. Readiness counts no record of this module as evidence.

## Limits

- `provenance_completeness` is left out: the independent level wants 100 %, which no sample shows. #38 judges it.
- The scorecard of #38 has no category for formal methods, and it counts tasks, not families. Both need a change there first.
- The sizes assume independent families with one true success rate.

`evaluate(product, level, capability, metric, source, results, controls=...)`
compares observed whole-family outcomes with the exact protocol threshold. For a maximum
adverse-event rate, mark each task correct when the adverse event did not occur. Report
absolute controls separately. Any failure or missing control keeps the result from passing.
Ungraded families remain visible. A threshold of 100% requires a complete population and
cannot be established by a finite confidence sample. Identities, task text and answers are
excluded from the returned report. The evaluation does not change readiness or owner decisions.

## Matched capability decisions

`decide(...)` takes the existing sealed binding, protocol and routing trial, an exact private
task-to-family roster and two `ArmEvidence` inputs from the trusted evaluator. Each arm pins the
trial digest, component configuration and identical budget. The registered task handles must be
the same in both arms. A complete fresh adjudication also supplies the bound commitment and evaluator
run. The adapter keeps task handles, family IDs and answers in evaluator custody.

Every capability metric is counted independently. Missing grades remain open, repeated variants
count once per family, and a missing critical control leaves the gate unassessed. A reported
critical failure or an observed family-level regression blocks the gate. The regression rule
is zero observed losses on matched families, and the reported per-metric bounds describe sampling
uncertainty. A zero-loss result does not establish population-level equivalence.

The sealed decision carries anonymous counts, bounds and record digests. Mock trials remain practice
even when an integration labels them fresh. Proposed thresholds, incomplete bindings and thin
family counts remain unassessed. A statistical gate result still grants nothing and leaves independent
acceptance at NOT_OBTAINED. S22's source-replay and cross-domain adapters can supply authenticated
observations through this boundary without transferring evaluator answers.
