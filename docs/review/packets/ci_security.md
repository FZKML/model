# Review packet: ci_security

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Can a hostile pull request, workflow, artifact or log make the collector, the parsers, the worker or this repository's own checks run code, leak a token or report a result that did not happen?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml-os | `d08dab5e2708404483e1245f33223eed7237a7ba` |

A review covers these commits only.

## Scope in this repository

- `.github/`
- `adapters/`
- `docs/infra/`
- `requirements.in`
- `requirements.txt`
- `src/ci_collector/`
- `src/parsing/`
- `src/task_pipeline/`
- `src/worker/`
- `tests/ci_controls/`
- `tools/`

## Expertise needed

GitHub Actions security: token scopes, forks, reruns, artifact handling. Sandboxing and safe parsing of archives.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `.github/workflows` | own workflows |
| model | `tools/check.py` | the check everyone relies on |
| model | `src/ci_collector/collect.py` | what is requested and what is believed |
| model | `src/parsing/archives.py` | hostile archives |
| model | `src/worker/runner.py` | job confinement |
| model | `tests/ci_controls/interface.py` | the twelve controls |
| model | `docs/verification/ci/results.md` | 9 of 12 controls not assessed at this commit |
| fzkml-os | `.github/workflows/unsafe-review.yml` | trusted check on untrusted changes |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_ci_receipt
python3 tools/run_tests.py test_ci_controls
python3 tools/run_tests.py test_ci_event
python3 tools/run_tests.py test_parsing
python3 tools/run_tests.py test_worker
```

## Accept only if

1. No workflow gives a write token or a secret to code from a pull request.
2. A skipped, canceled or rerun job cannot be read as a pass.
3. Each control that is not assessed has an owner and a reason.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- The worker accepts a mock only, until #22 has a containment decision.
- No live token, redirect or log was used in the tests.
- Metadata shows what GitHub says about a job, not what the job did.
- #91, #93 and #140, merged after this commit, change the collector and its results: at `93f0d205`, 6 controls passed and
  6 are not assessed. This packet does not cover them: ask for a request on a later commit to include them.
