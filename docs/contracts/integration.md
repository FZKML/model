# Rehearse merges before they happen

Two pull requests can each be green and still break `main` together. `tools/integration_check.py` merges candidate
commits in order, in a temporary copy, and names the first combination that breaks (#142).

It never changes the repository it reads, pushes, starts a workflow or repairs a file. **A clean rehearsal is not an
approval to merge.**

## Plan: safe for any commit

```bash
python3 tools/integration_check.py --base BASE --candidate FIRST --candidate SECOND
```

Give full 40-character commit ids that are already fetched. A plan reads Git objects only and **runs nothing from any
commit**. It finds:

- commits that the base or an earlier candidate already contains
- merge conflicts, with their paths
- published schema files that a candidate changes or removes

## Rehearsal: only for commits you trust

Add `--trusted`. **This runs the Python code of every commit you name, as you.** The network guard and the removed
environment variables catch accidents. They are not a sandbox. Never use it on a pull request from a stranger.

| Option | Adds |
|---|---|
| `--trusted` | For every combination: `tools/check.py --schemas`, every fixture generator, and `docs/programme/walk.py` against `walk.json`. For the last one also `tools/fixtures.py` as it is |
| `--tests all`, or `--tests test_a,test_b` | The tests on the last combination. If a class fails, the first combination where it fails |
| `--tests-every-prefix` | With `--tests`, check the base and every reached combination for failures, even if a later commit repairs them |
| `--test-timeout SECONDS` | Limit each test runner invocation. The default is 900 seconds |
| `--cache FOLDER` | Keeps generated digests between runs |
| `--report FILE` | The sealed record, kind `common.integration` |
| `--at UTC` | Pin the timestamp of the sealed record in `YYYY-MM-DDTHH:MM:SSZ` form for byte-for-byte replay |

Exit code 0: no problem found. 1: at least one combination has a problem. 2: refused. 130: interrupted.

## Reading the answer

Each entry is a step that broke something the step before it did not. In last-combination test mode the final
combination retains every observed failure and each failure is attributed only at its earliest verified prefix.
Runner-level failures, such as overwritten test definitions, use the original test invocation for attribution.
`needs` lists the candidates that are all needed
for it. One commit alone means that this candidate is broken by itself. None means that the base already was.

| Kind | Meaning |
|---|---|
| `merge_conflict` | Git cannot merge this path. A path under `tests/fixtures/` has detail `fixture_collision`. Later candidates are `not_reached` |
| `fixture_stale`, `output_stale` | A generated file differs. `expected` is the digest of what the generator makes, `actual` of what is committed. Null means no such file |
| `fixture_verdict` | A generated record is not accepted or refused as its name says |
| `schema_changed`, `schema_removed` | A schema file of the base differs. Published schemas never change |
| `schema_invalid` | `tools/check.py --schemas` fails |
| `schema_incompatible` | A committed, stale record no longer loads as its name says |
| `generator_failed`, `fixture_check_failed` | A generator raised or ended, or only `tools/fixtures.py` as a whole fails |
| `test_failed` | A test class fails, the runner times out, or the full runner detects overwritten definitions |

**Repair:** merge the candidates on a branch, run `python3 tools/fixtures.py --write`, and review the difference.

| Refusal | Cause |
|---|---|
| `moving_reference` | A branch, tag or short id |
| `history_incomplete`, `commit_missing` | A shallow or partial clone, or a missing object |
| `not_a_commit`, `unrelated_history` | Not a commit, or no common ancestor |
| `candidate_count`, `tests_need_trust`, `git_failed` | No candidate or over 64, `--tests` without `--trusted`, an unexpected Git error |

## Replay the failure of 2026-12-26

[#91](https://github.com/FZKML/model/pull/91), [#99](https://github.com/FZKML/model/pull/99) and
[#124](https://github.com/FZKML/model/pull/124) were green alone and left two stale fixtures on `main`.
[#139](https://github.com/FZKML/model/pull/139) repaired them.

```bash
git fetch origin main pull/91/head pull/99/head pull/124/head pull/139/head
```

```bash
python3 tools/integration_check.py --trusted --base 9494e9f5be11c7378eeb621ed2cc235260fd374d --candidate ae9208e38e8b02d880e594a98202f96578e12cef --candidate 687cb65a97fb389226a142a825548cee4c483538 --candidate 0bde25059c467260208b41a235f21f2dc4dbb678 --candidate b36828e936cbb131b118d7c3faae613af15d0baf
```

| Step | Result |
|---|---|
| Base | `walk.json` was already stale. No check compares it, so CI was green |
| After #91 and #99 | Nothing new |
| After #124 | `ci_report/valid/retried.json` and `ci_report/invalid/unknown_field--ignored-failures.json` are stale. **Needs #99 and #124 only.** #91 plays no part |
| After #139 | Clean. Its branch also contains the new `walk.json` |

## What the cache may skip

Generated digests are kept under a key made of every tracked file, the Python version, the installed packages and
this tool. Left out of the key are Markdown files, `tests/fixtures/`, `tests/test_*.py` and `walk.json`, because
generators have no reason to read them. One that does, or that starts a process, is noticed and never kept.

- Only what the generators make is kept. What is committed is read again every time.
- What looks wrong is generated again before it is reported.
- The last combination never uses the cache.
- Schemas and tests are never cached.
- Damaged entries are ignored. Someone who can write to the folder can still plant a false entry, so keep it private.

Measured on 4 cores with Python 3.13, 2026-12-27, one run each: base `5a9dac4` and the pull requests merged after it.
Four of the combinations have stale files, whose generators run again even with a full cache.

| Candidates | Plan | `--trusted`, empty cache | `--trusted`, full cache |
|---|---|---|---|
| 1 | 0.2 s | 34 s | 33 s |
| 5 | 0.3 s | 57 s | 40 s |
| 10 | 0.5 s | 103 s | 59 s |

Two of these seconds in every combination are the schemas, and up to 16 the programme walk. `--tests all` adds one
full test run, about three to four minutes, and more only if a test fails. The report is the same with and without a
cache.

## After an interruption

`Ctrl-C`, `SIGTERM` and `SIGHUP` stop every process and remove the temporary folder. After `SIGKILL` the processes end
by themselves, and the next run removes the folder. A run that is still going is never touched. Loss of power is not
tested.

To resume the generator work, pass the same base, candidates and private `--cache` directory. Only completed,
reusable generator results survive. Merge trees, schema checks, test results and the final fixture check are
recomputed.

## Optional use in CI

Not switched on, and no required check depends on it. A maintainer could run a plan by hand
(`workflow_dispatch`, `contents: read`, `fetch-depth: 0`, no secrets) over the open pull requests. `--trusted` does
not belong in a workflow that a stranger's pull request can start.

## Limits

- It rehearses one order. Another order can break at another step, and `main` may move meanwhile.
- `needs` drops one candidate at a time, so it is a set where each is needed, not always the smallest one.
- Merges use Git's default strategy. GitHub's can differ in rare cases.
- Merge driver and filter settings of your clone are not used.
- `schema_incompatible` looks at stale records only. A record that is still generated the same is checked by
  `fixture_verdict`.
- By default, only failures on the last combination are traced to earlier prefixes. Use `--tests-every-prefix`
  to detect transient failures. An attributed test failure identifies the first failing prefix in this order.
- Linux and macOS. Tested on Linux only.
