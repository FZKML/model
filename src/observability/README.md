# Metrics and cost (#40)

Answers: **what did one independently accepted result cost, with every failed attempt and review
included?** If that is not known, the answer says so instead of giving a number.

No real measurement exists yet. Every number in the tests and fixtures is invented.

## Records

| Record | Written by | Content |
|---|---|---|
| `metrics.attempt` | Whoever ran the attempt, when it ends | State, stage times, tokens, memory, energy, cost |
| `metrics.review` | The review tool | Seconds, cost, and a pointer to a verifier decision |
| `metrics.conflict` | Collector | Two different reports about one thing. Neither is used |
| `metrics.reservation` | Budget | Cost held for one attempt, then its real cost |
| `metrics.summary` | `summarize` | Counts, median, p95, cost per accepted run, alerts |

Every value has a basis: `measured`, `estimated` or `missing`. Missing is `null`, never 0.

There is no field for a prompt, path, repository, task name, error text or model input, and unknown
fields are refused. A run is named by `run_key(secret, task)`, an HMAC. Keep the secret outside this
repository: with it, a run can be linked to its task.

## Cost per accepted run

(cost of all attempts + cost of all reviews) ÷ independently accepted runs, rounded up.

| Status | Meaning | Number |
|---|---|---|
| `COMPLETE` | Every planned attempt and every due review reported a cost, nothing else was reported, and at least one run was accepted | Yes |
| `NO_ACCEPTED_RESULTS` | Money was spent and nothing was accepted | None. The total is shown |
| `COST_INCOMPLETE` | A report or a cost is missing, a report was not planned, or reports conflict | None. The known part is a lower bound |
| `EMPTY_COHORT` | Nothing was planned | None |

- `planned` must come from the broker's receipts (#20), not from the reports. Otherwise a lost report
  would make work look cheaper. `due` lists the reviews in the same way, from whoever ordered them.
  A run missing from `planned` with all its attempts cannot be noticed here.
- A run counts as accepted only if an attempt completed and `confirm` says yes. `confirm` must call
  `require_pass` of the verifier (#24) and check that the decision's commit is this run's result. Nothing
  here can accept anything.
- One decision counts for one run, and is given out so that as many runs as possible count.
- Median and p95 use the nearest rank. A timed-out attempt is included with the time until it was stopped,
  so real times are longer. Always show `count` next to a p95: with fewer than 20 values it is the maximum.
- Do not compare cohorts of different task classes.

## Serving a model

An attempt that used a model may add `serving` (version 1.1.0): the digest of the model arm, a cold or warm start,
load and generation time, and accelerator memory. The summary then adds:

| Value | How |
|---|---|
| Latency | The inference stage, separately for cold and warm starts. An unknown start is in neither |
| Peak memory, accelerator memory | Highest known value. If `missing` is above 0 the real peak may be higher |
| Tokens | Total of all attempts, failed ones too, and per accepted run |
| Throughput | Output tokens per 1,000 seconds, from attempts that report both tokens and time. `count` says how many |
| Accepted | Accepted runs per 10,000 planned. `null` while a report is missing, extra or disputed |

Pass `configuration` to refuse a cohort that mixes model arms. Compare arms only on the same tasks, with
`src/routing/` (#39). Reports without `serving` stay at version 1.0.0 and can be replayed as before.

## When telemetry fails

`Metrics.emit` never raises. It returns False and counts the loss in `dropped`, so running work keeps its own outcome.
Whoever makes the summary must pass the losses of all reporters as `lost`. It then shows `COST_INCOMPLETE`.
A process that stops loses its count, so `planned` and `due` remain the main protection. `Budget` is the opposite: if it cannot be read, new work is refused.

## Budget

`Budget.admit` holds the highest cost of an attempt before it starts, and refuses it if the total would pass
the limit. `settle` replaces the hold with the real cost, even when that is higher. An unknown cost keeps the
hold. An overrun stops new work only; running work is limited by its lease. Give it the governance store's
ledger, so that restoring an old product ledger does not give money back.

## Dashboard

One page per task class and week. Always show the status, count and basis next to a number.

| Panel | Shows |
|---|---|
| Cost | `per_accepted_microunits`, or the status in words. Attempts and reviews as two parts |
| Outcomes | Planned, reported, missing, conflicting, by state, retried, accepted |
| Time | Median and p95 per stage, with count. Queue first, because it is a capacity question |
| Resources | Peak memory, tokens, energy, each with its count of missing values |
| Budget | Limit, held, spent |

## Alerts

Owners are roles. Nobody is appointed yet, and nothing sends these alerts.

| Alert | Owner | First step |
|---|---|---|
| `budget_overrun` (refusal) | Policy owner | Leave new work stopped. Approve a new limit or end the week |
| `conflicting_reports` | Security owner | Treat as a fault or tampering. Find both senders |
| `reports_missing`, `cost_missing` | Operator | Compare broker receipts with reports. Do not publish a cost |
| `unplanned_reports` | Operator | Find out why the plan lacks them. Do not publish a cost |
| `no_accepted_results` | Owner of the task class | Stop retries. Look at reviews and failures |
| `attempts_timed_out` | Operator | Check queue and stage times before raising a limit |

## Retention

Proposed. The policy owner decides.

| Record | Keep |
|---|---|
| Attempts, reviews, conflicts | 90 days |
| Reservations | Until the budget closes, then 90 days |
| Summaries | 2 years |
| Secret for run keys | One quarter, then replace. Old runs can then no longer be linked |

The shared ledger only appends, so expiry means starting a new ledger file each quarter and deleting the old
one whole. That deletion is not implemented.

## Capacity: measured or estimated

| Quantity | Measured | Estimate in use | How to measure |
|---|---|---|---|
| Queue delay and stage times | No | None | `metrics.attempt` from a real worker |
| Worker limits | No | Profiles in `specs/worker/profiles.json` (#21) | Matched workloads of #22 |
| Peak model memory | No | Method in `docs/infra/isolation/` (#22) | One model, one host, fixed context |
| Tokens per second, load time | No | None | `serving` of the same run |
| Energy | No | None | Wall meter. Without one it stays `missing` |
| Review time | No | None | `metrics.review` |

No hardware should be sized from this table until its second column says yes.
