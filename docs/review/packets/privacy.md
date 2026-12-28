# Review packet: privacy

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Do the observer views and the accounting say truthfully what each party learns, and is no view missing for the pilot?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml | `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` |

A review covers these commits only.

## Scope in this repository

- `src/domain_reasoning/`
- `src/observability/`
- `src/privacy/`

## Expertise needed

Differential privacy accounting, secure aggregation and disclosure analysis.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `src/privacy/views.py` | who sees what |
| model | `src/privacy/accounting.py` | composition of releases |
| model | `src/privacy/assess.py` | when a claim is refused |
| model | `src/observability/collect.py` | what metrics may contain |
| fzkml | `specs/m0/security-v0.1.md` | Core's security statement |
| fzkml | `crates/fzkml-run/src/accounting.rs` | Core's accounting |
| fzkml | `docs/S02-CROSS-ROUND-COVARIANCE.md` | dependence between rounds |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_privacy
python3 tools/run_tests.py test_observability
```

## Accept only if

1. The accounting is recomputed by hand for one valid and one refused release.
2. Every party and every listed coalition has a view, and the reviewer names any that are missing.
3. The exact weighted sum for three clients is judged acceptable or not, with a reason.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- The pilot adds no noise and claims no differential privacy.
- Views are declarations. Nothing observes a process, network or log.
- Timing is a stated condition and is not checked.
