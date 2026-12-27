# Results for the CI collector (#27)

Both runs are about `src/ci_collector/` on `main` at commit `93f0d201`, 2026-12-27.

**The collector: 6 controls passed, 0 failed, 6 not assessed. Outcome `NO_DECISION`.** The six open ones have code
that passes, but it is switched off and the collector does not use it. **They stay open.**

| Id | Control | The collector | Separate, switched-off code |
|---|---|---|---|
| c01 | Redirect and credential isolation | **Passed**, 8 cases | |
| c02 | Trusted digest admission | Not assessed | Passed, 8 cases |
| c03 | Bounded streaming download | **Passed**, 7 cases | |
| c04 | Safe bounded decompression | Not assessed | Passed, 12 cases |
| c05 | Redaction before persistence | Not assessed | Passed, 5 cases |
| c06 | Transactional checkpoints and replay | **Passed**, 3 cases | |
| c07 | Strict UTF-8 and closed schema | **Passed**, 12 cases | |
| c08 | Exact attribution | **Passed**, 10 cases | |
| c09 | Telemetry failure isolation | Not assessed | Passed, 6 cases |
| c10 | Stable unique assertion ids | Not assessed | Passed, 8 cases |
| c11 | Semantic fixture validation | Not assessed | Passed, 8 cases |
| c12 | Exact patch binding | **Passed**, 8 cases | |

| Sealed matrix | Subject | Adapter |
|---|---|---|
| [`matrix-93f0d20.json`](matrix-93f0d20.json) | The collector | `tests/ci_controls/collector.py` |
| [`evidence-93f0d20.json`](evidence-93f0d20.json) | `ci_collector.evidence`, which nothing calls | `tests/ci_controls/evidence.py` |

**Why the six stay open.** The owner decided on 2026-12-25 that c02, c04, c05, c09, c10 and c11 stay open until a
component downloads artifacts or logs, and that this component must pass them. No component does. Functions that pass
alone say nothing about whether a later caller uses them, or uses them correctly.

## What changed since the last results

At `4409df2`, 3 controls passed. c01, c03 and c12 are new, because the collector now has its own download client (#91) and
binds a decision to the patch digest (#93). The earlier matrices and the adapter they used are in this folder at commit
`93f0d201`.

One case is new, for c10: two assertions with the same name in different files. A fault put into the code on purpose had
shown that no case covered it. The code passed it at once.

## Defects found and fixed

The first run, on commit `d47faa4c80c8a9b9c2423f0083cd56664dc06caa`, showed two defects:

| Defect at `d47faa4` | At `42bc579` and later |
|---|---|
| The pull request's base had moved, and the decision was still `PASS` | `NO_DECISION`, `stale_base` |
| The run belonged to a pull request whose head was another commit, and the collection was `COMPLETE` | `INCOMPLETE`, `pull_request_at_another_commit` |

## Replay

The tested commit does not contain the new adapters, so replay on a commit that has this page and the same `src/`. The
output must equal the sealed matrix byte for byte.

```bash
git diff --exit-code 93f0d201 -- src
```

```bash
PYTHONPATH=src:.:tests python3 -m ci_controls.collector github.com/fzkml/model 93f0d205155abaf87dccea005625a4ddbafee6c6 2026-12-27T10:15:00Z
```

```bash
PYTHONPATH=src:.:tests python3 -m ci_controls.evidence github.com/fzkml/model 93f0d205155abaf87dccea005625a4ddbafee6c6 2026-12-27T10:15:00Z
```

The first takes about a minute. `tests/test_ci_controls.py` runs all cases but c06 again at every check, and fails if the code no
longer gives the published results.

## Limits

- The adapters decide what counts as offered. They need a reviewer too.
- Acceptance is replaced by a stand-in that says yes to everything, so that only the collector's own checks count.
- For c01 every HTTPS origin in a case is a permitted destination. The collector's real list is shorter and is not tested here.
- For c12 the scope of a run is taken from the run itself. A changed scope is not among the cases.
- The cases ran offline against an invented GitHub. No real run, token or artifact was used.
- An AI session run by the same person as the collector's wrote this. It is not independent acceptance.
