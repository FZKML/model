# Results for the CI collector (#27)

Subject: `src/ci_collector/` on `main` at commit `4409df2cb6384ae2ef55a8350ea3100f6690d3ec`. Sealed matrix:
[`matrix-4409df2.json`](matrix-4409df2.json). Two earlier commits gave the same status for every control:
[`matrix-ba97f05.json`](matrix-ba97f05.json) and [`matrix-42bc579.json`](matrix-42bc579.json).

**3 controls passed, 0 failed, 9 not assessed. Outcome `NO_DECISION`.** One of the nine, c12, was partly tested.

| Id | Control | Status | Why |
|---|---|---|---|
| c01 | Redirect and credential isolation | Not assessed | Downloads go through the `gh` program, which the offline cases cannot reach |
| c02 | Trusted digest admission | Not assessed | Artifact digests are copied, never checked against bytes |
| c03 | Bounded streaming download | Not assessed | Same as c01. The collector's README states it has no size limit |
| c04 | Safe bounded decompression | Not assessed | No archive is ever opened |
| c05 | Redaction before persistence | Not assessed | No log is stored. Receipts with a secret-shaped text are refused whole |
| c06 | Transactional checkpoints and replay | **Passed** | Killed at each executed line, then run again: nothing lost, repeated or half-written |
| c07 | Strict UTF-8 and closed schema | **Passed** | 12 of 12 cases |
| c08 | Exact attribution | **Passed** | 10 of 10 cases. Artifact digests are compared with what GitHub reports |
| c09 | Telemetry failure isolation | Not assessed | It does not run inside a source job |
| c10 | Stable unique assertion ids | Not assessed | It assigns no assertion ids |
| c11 | Semantic fixture validation | Not assessed | It compares no result with a fixture |
| c12 | Exact patch binding | Not assessed | 6 of 8 cases passed. No call takes a patch digest. The collector's README argues that base and head commits fix the patch |

c02, c04, c05, c09, c10 and c11 are about operations this collector avoids. **The owner decided on 2026-12-25:**
they stay open until a component downloads artifacts or logs, and that component must pass them. There is no
"not applicable". c01, c03 and c12 were not part of that decision and are open too.

## Defects found and fixed

The first run, on commit `d47faa4c80c8a9b9c2423f0083cd56664dc06caa`, passed two controls and showed two defects.
Acceptance was replaced by a stand-in that says yes to everything, so that only the collector's own checks
counted.

| Defect at `d47faa4` | At `42bc579` |
|---|---|
| The pull request's base had moved, and the decision was still `PASS` | `NO_DECISION`, `stale_base` |
| The run belonged to a pull request whose head was another commit, and the collection was `COMPLETE` | `INCOMPLETE`, `pull_request_at_another_commit` |

## Replay

Check out the tested commit first.

```bash
git checkout --detach 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
```

```bash
PYTHONPATH=src:.:tests python3 -m ci_controls.collector github.com/fzkml/model 4409df2cb6384ae2ef55a8350ea3100f6690d3ec 2026-12-25T20:15:00Z
```

The output must equal the sealed matrix byte for byte. It takes less than a minute.

## Limits

- The adapter, `tests/ci_controls/collector.py`, decides what counts as offered. It needs a reviewer too.
- The cases ran offline against an invented GitHub. No real run, token or artifact was used.
- An AI session run by the same person as the collector's wrote this. It is not independent acceptance.
