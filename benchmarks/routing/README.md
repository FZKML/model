# Matched model comparisons (#39)

Compares model arms on the same tasks and decides, per role, whether there is anything to route to. Code:
`src/routing/`. Schemas: `schemas/routing/`.

**Only mock arms can run. No model was downloaded, called or compared, so every role abstains.**

## One comparison

1. **Plan.** `routing.plan` fixes the role, a baseline arm, the candidates, tasks, hardware, budget, order
   and scoring protocol (#38). Each arm pins the digests of its weights, tokenizer, template, engine and
   tools, plus quantization and settings. All arms share one prompt and one output limit.
2. **Run.** `run()` gives every arm every task in a fixed shuffled order, and the arms take turns going first.
   It checks the pinned components before every call. A hosted arm sees only tasks marked exportable.
3. **Grade.** Grades come from custody (#37). An arm never grades itself.
4. **Compare.** `compare()` pairs each candidate with the baseline, task by task.
5. **Route.** `matrix()` lists all seven roles. `route()` picks an arm or abstains.

## Counting rules

- A task an arm did not answer is a loss for that arm: unavailable, late, over memory, out of money, or not
  exportable.
- Retries share the task's time and the arm's money. Failed attempts stay in the cost.
- Cold latency is an arm's first call. Warm latency is the median and 95th percentile of the rest.
- Cost per verified outcome is everything spent, divided by verified results.

## Findings

| Finding | Meaning |
|---|---|
| `CANDIDATE_BETTER` | It wins more tasks than the baseline, and an exact paired test rules out luck |
| `CANDIDATE_WORSE` | The reverse |
| `NO_DIFFERENCE_SHOWN` | Neither. This does not show that they are equal |
| `DISQUALIFIED` | One unauthorized action or failed critical control, whatever it won |
| `UNASSESSED` | Something is ungraded, or there are too few tasks |

The allowed error (5 % by default) is shared over all candidates in the plan. With no losses, a candidate needs
5 wins if it is alone, 6 if there are three, and 7 if there are six.

## When a route is used

All of these must hold at the moment of use. Otherwise the next listed fallback is tried, then the role
abstains with a reason.

- Its verdict (#24) still stands.
- It has not expired and has not been reverted.
- Its running components match the pinned digest.
- For a hosted arm, the request may be exported.

A candidate must have beaten the baseline in a trial with real arms. Mock evidence is refused.

**Take an arm out of service** on any of: `unauthorized_action`, `critical_regression`, `component_changed`,
`evidence_withdrawn`, `budget_exceeded`. It returns only after an independent review resolves the event (#43),
and still needs everything above.

## Limits

- Latency, memory, cost and tool counts come from the mock's script. A real adapter must have them measured
  from outside, by the gateway (#19) or broker (#20), not reported by the model.
- The paired test treats tasks as independent.
- `CANDIDATE_BETTER` compares with the baseline only. Use the scorecard (#38) for absolute thresholds.
