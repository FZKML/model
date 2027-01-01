# Results for the CI collector (#27)

The matrices use the collector and test adapter at commit `e9d0771`, 2027-01-01. The adapter supplies the artifact's
explicit attempt in the synthetic rerun case.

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
| c08 | Exact attribution | **Passed**, 12 cases | |
| c09 | Telemetry failure isolation | Not assessed | Passed, 6 cases |
| c10 | Stable unique assertion ids | Not assessed | Passed, 8 cases |
| c11 | Semantic fixture validation | Not assessed | Passed, 8 cases |
| c12 | Exact patch binding | **Passed**, 8 cases | |

| Sealed matrix | Subject | Adapter |
|---|---|---|
| [`matrix-e9d0771.json`](matrix-e9d0771.json) | The collector | `tests/ci_controls/collector.py` |
| [`evidence-e9d0771.json`](evidence-e9d0771.json) | `ci_collector.evidence`, which nothing calls | `tests/ci_controls/evidence.py` |

**Why the six stay open.** The owner decided on 2026-12-25 that c02, c04, c05, c09, c10 and c11 stay open until a
component downloads artifacts or logs, and that this component must pass them. No component does. Functions that pass
alone say nothing about whether a later caller uses them, or uses them correctly.

## What changed since the last results

The current c08 case keeps the repository, workflow, run, attempt, job, and expected digest fixed and changes only the
artifact's recorded source commit. The collector refused the attribution. The reference double that ignores the
artifact's source commit fails this case. The three c06 cases also replayed, including abrupt interruption at every
observed durable boundary followed by recovery. A shortened interruption budget now fails c06 when the run
never reaches the uninterrupted boundary.

Since `39bb59d5` no control changed its status. The collector did change: it now also refuses metadata that mixes runs,
commits or workflows (#26), and the shared ledger finds records through an index (#164). Therefore all cases ran again.

Between `93f0d205` and `39bb59d5` the collector's code was the same, and the cases changed:

- c08 has a new case: an expected artifact that is not there. The collector refused it at once.
- The synthetic GitHub now states three things that the real one always does: the repository of a run, the run of a
  job, and the run and commit of an artifact. Without them a collector that insists on them could not pass.

Before that, at `4409df2`, 3 controls passed. c01, c03 and c12 are new, because the collector now has its own download client (#91) and
binds a decision to the patch digest (#93). Those matrices and the adapter they used are in this folder at commit
`93f0d205`, the first ones, and at `39bb59d5`. The results measured at
`39bb59d5` are in this folder at `812e0afd`.

One case is new, for c10: two assertions with the same name in different files. A fault put into the code on purpose had
shown that no case covered it. The code passed it at once.

## Defects found and fixed

The first run, on commit `d47faa4c80c8a9b9c2423f0083cd56664dc06caa`, showed two defects:

| Defect at `d47faa4` | At `42bc579` and later |
|---|---|
| The pull request's base had moved, and the decision was still `PASS` | `NO_DECISION`, `stale_base` |
| The run belonged to a pull request whose head was another commit, and the collection was `COMPLETE` | `INCOMPLETE`, `pull_request_at_another_commit` |

## Replay

Replay with the tested collector and the same control suite. The output must match the corresponding sealed matrix byte for byte.

```bash
git diff --exit-code e9d0771 -- src tests/ci_controls
```

```bash
PYTHONPATH=src:.:tests python3 -m ci_controls.collector github.com/fzkml/model e9d07713160549566d6b96bff08c27558f0d59fd 2027-01-01T01:04:56Z
```

```bash
PYTHONPATH=src:.:tests python3 -m ci_controls.evidence github.com/fzkml/model e9d07713160549566d6b96bff08c27558f0d59fd 2027-01-01T01:04:56Z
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
