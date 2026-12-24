# Results for the collector in #62 (#27)

Subject: `src/ci_collector/` at commit `d47faa4c80c8a9b9c2423f0083cd56664dc06caa`. Sealed matrix:
[`matrix-d47faa4.json`](matrix-d47faa4.json).

**2 controls passed, 0 failed, 10 not assessed. Outcome `NO_DECISION`.** Two of the ten were partly tested.

| Id | Control | Status | Why |
|---|---|---|---|
| c01 | Redirect and credential isolation | Not assessed | Downloads go through the `gh` program, which the offline cases cannot reach |
| c02 | Trusted digest admission | Not assessed | Artifact digests are copied, never checked against bytes |
| c03 | Bounded streaming download | Not assessed | Same as c01. The collector's README states it has no size limit |
| c04 | Safe bounded decompression | Not assessed | No archive is ever opened |
| c05 | Redaction before persistence | Not assessed | No log is stored. Receipts with a secret-shaped text are refused whole |
| c06 | Transactional checkpoints and replay | **Passed** | Killed at each of 297 executed lines, then run again: nothing lost, repeated or half-written |
| c07 | Strict UTF-8 and closed schema | **Passed** | 12 of 12 cases |
| c08 | Exact attribution | Not assessed | 9 of 10 cases passed. No call takes an expected artifact digest |
| c09 | Telemetry failure isolation | Not assessed | It does not run inside a source job |
| c10 | Stable unique assertion ids | Not assessed | It assigns no assertion ids |
| c11 | Semantic fixture validation | Not assessed | It compares no result with a fixture |
| c12 | Exact patch binding | Not assessed | 5 of 8 cases passed. No call takes a base commit or patch digest |

c02, c04, c05, c09, c10 and c11 are about operations this collector avoids. The rule in #27 has no "not
applicable": **the owner must decide who answers for each**, or these stay open.

## Findings beyond the cases

Reproduced with acceptance replaced by a stand-in that says yes to everything, so that only the collector's own
checks count. In real use, its `PASS` also needs the verifier (#24).

1. **A moved base is not noticed.** `decide()` takes the current head but not the current base. The receipt
   records the old base, and the decision is still `PASS`.
2. **A pull request at another commit is not noticed.** If GitHub links the run to a pull request whose head
   is not the commit that ran, the collection is `COMPLETE` and the decision can be `PASS`.

## Replay

The collector is on another branch, so merge it into a scratch checkout first.

```bash
git merge --no-edit d47faa4c80c8a9b9c2423f0083cd56664dc06caa
```

```bash
PYTHONPATH=src:.:tests python3 -m ci_controls.collector github.com/fzkml/model d47faa4c80c8a9b9c2423f0083cd56664dc06caa 2026-12-24T18:00:00Z
```

The output must equal the sealed matrix byte for byte. It takes about 25 seconds.

## Limits

- The adapter, `tests/ci_controls/collector.py`, decides what counts as offered. It needs a reviewer too.
- The cases ran offline against an invented GitHub. No real run, token or artifact was used.
- An AI session run by the same person as the collector's wrote this. It is not independent acceptance.
