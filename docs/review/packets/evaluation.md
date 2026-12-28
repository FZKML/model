# Review packet: evaluation

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Are the scorecard, routing comparison, experiment cards and evaluator isolation sound enough that a passing result means what it says?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |

A review covers these commits only.

## Scope in this repository

- `benchmarks/`
- `specs/evaluation/`
- `src/domain_reasoning/`
- `src/eval_isolation/`
- `src/evaluation_planning/`
- `src/experiments/`
- `src/reproduction/`
- `src/routing/`
- `src/scorecard/`
- `src/specialization_plan/`
- `src/trial_replay/`

## Expertise needed

Design of experiments and benchmarks: paired tests, small-sample intervals, multiplicity, contamination and leakage.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `benchmarks/protocol/README.md` | thresholds and counting rules |
| model | `src/scorecard/confidence.py` | exact lower bound |
| model | `src/routing/trial.py` | paired comparison |
| model | `src/experiments/statistics.py` | bootstrap and margins |
| model | `src/eval_isolation/custody.py` | who may see an answer |
| model | `src/reproduction/delta.py` | comparison of two runs |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_scorecard
python3 tools/run_tests.py test_routing
python3 tools/run_tests.py test_experiments
python3 tools/run_tests.py test_eval_isolation
python3 tools/run_tests.py test_reproduction
```

## Accept only if

1. The planned sample sizes are recomputed independently and agree.
2. Treating tasks as independent is accepted, or a correction is named.
3. No party that is being tested can reach an answer in the documented deployment.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- No benchmark task has been written and nothing has been scored.
- The 50 older tasks were visible to engineering sessions. They can only show regressions.
- No correction for several registrations of one question is applied.
- Keeping the answer file from a tested process needs a separate account or machine.
