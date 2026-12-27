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

Suggested stages, each useful alone:

1. Decide the thresholds. Until then no number of tasks shows a level.
2. Write the supervised set for one product: 316 families.
3. Look at the result before paying for the other product or for the independent set.

## What the evaluator has to do

- Write tasks outside engineering, and keep the answers in the custody of #37. Give this planner **counts only**.
- State the families honestly. Tasks that share a template, a change or an idea are one family. The planner cannot check that.
- After a run, count with `collapse`: a family is good only if every task in it is.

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

## Limits

- `provenance_completeness` is left out: the independent level wants 100 %, which no sample shows. #38 judges it.
- The scorecard of #38 has no category for formal methods, and it counts tasks, not families. Both need a change there first.
- A capability without any fresh family is listed with 0. There is no threshold for a capability.
- The sizes assume independent families with one true success rate.
