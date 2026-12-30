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

## Will it fit: capacity planning (#161)

`plan_capacity` calculates, before any host is chosen, which contexts and how many sequences a build fits.
It is an estimate. Every report says `authorizes_run: false` and `NO_DECISION`.

```bash
python3 tests/capacity_support.py plan    # one report over invented hosts and builds
python3 tests/capacity_support.py bench   # time the planner and 10,000 simulated arrivals
```

| Record | Content |
|---|---|
| `metrics.host` | RAM, accelerator memory, what stays reserved, headroom, separate or unified memory, expiry |
| `metrics.layout` | One exact build in one runtime: weights, mapped weights, runtime, temporary buffers, activations, cache layout |
| `metrics.capacity` | Each combination: bytes needed, whether it fits, what limits it, and what is unknown or assumed |
| `metrics.admission` | A simulated queue. Its times are invented and say nothing about the speed of a model |

**How the bytes are counted**

| Part | Rule |
|---|---|
| Usable memory | Total less headroom, rounded down, less the reserve. Never below zero |
| Cache of one sequence | For prompt and longest answer together, in whole blocks: 2 × layers × tokens × ⌈KV heads × head size ÷ block⌉ × block bytes |
| Sliding window | At most the window. If nobody knows whether there is one, the build is not assessed |
| Fixed state | For layers that keep state instead of tokens: bytes per sequence, whatever the context |
| Batch | Activation bytes per token × batch tokens. A batch smaller than the number of sequences does not fit |
| Unified memory | RAM and accelerator parts are added up. Mapped weights are the same pages and count once |

A precision is a separate build with its own layout, because its real file size and cache type have to be stated.

**When something is unknown.** The build is `UNASSESSED`, `unknown` names each field, and no combination is shown. An
expired host, or one described in the future, does the same to every build. `assumed` lists what was stated or estimated and not measured.
`feasible` raises `capacity_unassessed` or `capacity_exceeded`, so a caller cannot read a gap as a yes.

**The queue.** `simulate` serves in order of arrival and reserves the whole need of a request before it starts. A large
request at the front is not overtaken, so it cannot starve, and smaller ones wait behind it. Memory comes back exactly once,
on completion, cancellation or the end of the mock lease. It uses no broker: real leases belong to #20.

**Limits.** Not modelled: several accelerators, layers split between memories, shared prompt prefixes, a draft model, adapters,
images, fragmentation, and cache paged out to disk. Such a setup needs a new layout version, not a guess in an existing field.
No host has been measured, so every number so far is invented.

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
| Peak model memory | No | `plan_capacity`, and the method in `docs/infra/isolation/` (#22) | One model, one host, fixed context |
| Tokens per second, load time | No | None | `serving` of the same run |
| Energy | No | None | Wall meter. Without one it stays `missing` |
| Review time | No | None | `metrics.review` |

No hardware should be sized from this table until its second column says yes.

#### Runtime-specific workload cells

`plan_workload` accepts a `RuntimeLimits` observation keyed to one host and
layout digest. The layout already pins the build and runtime. It limits input,
output, combined context tokens, batch tokens and active sequences independently.
A timed estimate includes the measured startup allowance. A total deadline
uses `total_budget_ms` and `elapsed_ms` from the arrival clock. Throughput used
for a non-synthetic host must be measured for exactly the multiset of prompt
and output reservations in that batch. Missing, stale or incompatible evidence
stays unassessed. The original memory sweep remains an offline estimate.

### Detailed terminal costs

A metrics producer can supply an exact disposition in a version 1.2 attempt.
Successful, refused, expired, failed, cancelled, late and resource-limited
attempts get distinct counts and known/missing costs. A legacy state that
could describe more than one disposition stays unknown in a mixed cohort.
The report binds the exact planned and retained inputs with a cohort digest.
All attempt and review costs still count against independently accepted
results, and an incomplete numerator or empty denominator leaves the unit
cost unknown. Neither an early refusal nor a late reply establishes a result.
