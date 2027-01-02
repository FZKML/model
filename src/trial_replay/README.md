# Trial replay

Runs a matched routing trial from start to finish, without a model and without a network (#146). It shows that
the parts fit together and that every attempt is counted. It says nothing about any model.

| File | What it does |
|---|---|
| `plan.py` | fixes tasks, arms, seed and equal limits before the first attempt, and derives the plan of `src/routing/` |
| `baseline.py` | the reference arm: ordinary code that reads the same prompt and abstains where it has no rule |
| `script.py` | what a written provider answers on each attempt, and a clock that moves only when the script says so |
| `replay.py` | runs the plan through `routing.run`, one gateway call per attempt, and reports to `src/observability/` |
| `service.py` | what the same trial would have asked of one host: memory, waiting, starts, tokens, reviews and cost |
| `report.py` | totals per arm, paired coverage, and the way back to single attempts |

```python
plan = compile_plan(routes, ["practice:privacy_security:3", ...], seed=7, caps=caps, created_at=now, policy_epoch=0)
done = replay(plan, {"alpha": Arm(manifest, profile, script, ask, clock), ...}, reviews={}, secret=secret, now=now)
check_report(done.report, done.attempts)     # adds everything up again
drill_down(done.attempts, "run:…")           # the attempts behind one number
```

`ask` sends one prompt through a gateway that the caller has set up with its own lease and policy. This module holds no key.

Tasks are given by name and made again here: `practice:<category>:<seed>`, or a specialist case of #163 such as
`specialist:rust_features:7:3` or `specialist:rust_features:7:3:suggested_answer`. A plan with a specialist case has version 1.1.0. There is no way to hand in a text or an answer, so an evaluator's task cannot
get in, and the module does not import the store of answers (`src/eval_isolation/`).

## What is refused

| Code | Reason |
|---|---|
| `not_a_practice_task` | the name is not one that the public generators `practice.py` and `specialist.py` in `src/scorecard/` know |
| `live_endpoint` | a hosted route, or an address that is not under `.invalid`; loopback is refused too, because a server could run there |
| `limits_not_equal` | profiles differ in context, output or time limit |
| `manifest_mismatch` | manifest, profile and the gateway's receipt do not name the same build |
| `workload_mismatch` | a request had another prompt, seed, temperature, output limit or model name than planned |
| `arm_missing`, `plan_mismatch`, `component_mismatch` | what is given is not what was planned |
| `receipt_not_fresh` | one gateway receipt was given for two attempts |
| `attempts_not_reconciled`, `cost_not_reconciled` | routing, budget and metrics do not agree |
| `attempts_incomplete`, `totals_mismatch` | a report does not follow from its attempts |

## How things are counted

- An attempt is a gateway call, a refusal before the call, or a stop because the money ran out. All three are listed.
- Before a call, the arm's budget holds the highest cost that the profile allows. An unknown cost keeps that hold.
- An unknown time uses up what is left of the task. So a gap never makes an arm look cheap or quick.
- Unknown values stay `null` or `missing` in the report. The amounts that counted are listed apart as `charged`.
- Values from a script are `estimated` in the metrics, never `measured`.
- Nobody independent decides anything here. So the number accepted is always zero, cost per accepted result is withheld,
  and no arm is ranked. `routing.matrix` refuses the result as `mock_evidence`.
- The practice counts come from public tasks with public answers. They test the grading and are not a benchmark.
- A specialist case is `correct` only with the right names and the right citations, or if a right abstention names what is missing.
  So `abstained` counts only abstentions that were not asked for. The rules arm has no rule for these cases and always abstains.
- Reports and attempts hold no prompt, answer or task name. Only `Replay.trials` does, for grading, and it is not a record.

## On one host

```python
service(plan, done, {"alpha": layout, "beta": layout}, host, Load(sequences=4, batch_tokens=512, most_waiting=8, gap_ms=1000), now=now)
```

| Value | Where it comes from |
|---|---|
| Whether the arm fits, and its peak | Calculated by `plan_capacity` (#161) for the context limit of the plan and the sequences of `Load` |
| Queue delay | `simulate` (#161). Each task reserves its prompt and longest answer, and holds it through all its retries |
| Cold and warm latency, loading, tokens per second | The script, through the metrics of #40. The first call of an arm is cold |
| Failures, retries, abstentions | The replay |
| Share of reviews in the cost | Only if every cost is known and every answer was looked at. Otherwise `null` |
| Cost per verified result | Always withheld. Nobody independent has decided anything |

- Tasks, prompts, limits, arrivals and `Load` are the same for every arm. The arrivals are drawn from the seed of the plan.
- An arm with an unknown layout, or any arm on an expired host, is `UNASSESSED` and gets no queue. One that needs too much is
  `DOES_NOT_FIT`. What its script said is still counted, because attempts must not disappear.
- `peak.calculated_bytes` is the loaded model with every sequence at its longest. `peak.reserved_bytes` is what the queue held.
  `peak.stated_bytes` is what the script claims. None of them was measured.
- The record says `measured: null` and `ranking: null`, and its schema allows nothing else.
- Several sequences at once slow each other down on a real engine. The simulation ignores that, so real queues are longer.

## Commands

```bash
python3 tools/run_tests.py test_trial_replay
python3 tests/trial_support.py report --tasks 10
python3 tests/trial_support.py service --tasks 10
python3 tests/trial_support.py bench --tasks 10
```

`bench` prints harness times, which are measured, apart from the invented numbers of the script.

Measured on 2026-12-27 on one shared Linux container with four cores, one process, Python 3.13, one run each, with the
budget change of pull request 178 applied. Without it 100 tasks took 188 seconds on the same machine while it was busy.

| Tasks | Attempts | Gateway calls | Replay | Gateway and broker | Routing, grading, accounting | Tasks per minute |
|---|---|---|---|---|---|---|
| 10 | 33 | 23 | 5.5 s | 4.0 s | 1.5 s | 109 |
| 100 | 326 | 226 | 55.3 s | 41.0 s | 14.3 s | 109 |
| 1000 | 3242 | 2242 | 649 s | 473 s | 176 s | 93 |

Other tests ran beside the run with 1000 tasks. A gateway call takes about 0.2 s, because every call verifies the model's
manifest, attestation, profile and lease again. The time of a real model would come on top.

## Limits

- The gateway asks for one answer per request and has no streaming here, so time to the first token is not covered.
- A provider error reaches this module as `provider_failed`. What went wrong is not passed on.
- The baseline has rules for two of the eight kinds of task. Its time and memory are not measured, so they are `missing`.
- One process, one attempt at a time. Nothing here shows how a real server behaves under load.

## Verify retained accounting

`check_replay(done)` checks the report and attempt sequence, reconciles each observation and terminal
budget charge, and rebuilds the pinned summaries from the retained metrics and reviews. It leaves the
original ledger and report intact. A missing review, observation, reservation, or summary fails the audit.
The audit uses the current metrics schema, which groups terminal outcomes into the existing coarse states.

## Arrival-relative scheduling

`deadline_service(plan, replay, layouts, host, load, now=..., run_secret=...)` produces a sealed
synthetic companion to the original `service()` report. Use the same opaque-run secret
as the original replay. Each run uses its retained
attempt durations. An unknown duration ends that simulated task as unknown.
Retries and admissions keep the original deadline, measured from arrival.
The trace is identified by its digest and contains input ordinals only. A
completed attempt at the exact deadline wins. Otherwise cancellation precedes
deadline and lease expiry, and all releases precede admission. After a deadline,
soft mode can record a late completion and hard mode stops service. Queue
expiry, lease expiry, explicit cancellation, overload and missing work have
separate reasons. A refusal before a deadline is counted as a refusal.

`Schedule` supports FIFO, earliest deadline first and priority, with a stable
arrival/ordinal tie-break. FIFO remains the default. Each dispatch reserves
both cache bytes and batch tokens until release. A bounded collection window
can gather a batch when the host is idle. A contention curve sets per-sequence
service rates in integer thousandths, recalculated whenever occupancy changes.
Fixed duration is the one-rate control.

Run `PYTHONPATH=src python3 -m trial_replay.benchmark_deadlines --arrivals 10000 --seed 240`
for both runs of each policy at 1, 2, 4 and 8 slots. The report includes simulated
latency, peaks, throughput and deadline misses, plus Python CPU and process RSS.
It checks for one terminal event per request and one release per dispatched attempt.
The scheduling rates are assumptions. This report grants no authorization.
