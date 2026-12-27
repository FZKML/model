# Open pull requests, tested together (#1)

State: 2026-12-25, 22:50 UTC. This page is a snapshot. Once one of them changes or merges, it is out of date.

**All of them fit together, but `main` can go red in between.** Each pull request is green alone. Some
generated fixtures have to be written again after certain merges.

**All of it has been merged since.** [`status.md`](status.md) shows what is on `main` now. This page is kept as history.

## Since then

State: 2026-12-26, `main` at `9494e9f`. Everything below is merged, with these exceptions:

| Pull request | State |
|---|---|
| [#123](https://github.com/FZKML/model/pull/123) | **Says merged, but is not on `main`.** It went into the branch of [#117](https://github.com/FZKML/model/pull/117), after that was merged. [#137](https://github.com/FZKML/model/pull/137) brings its content |
| [#91](https://github.com/FZKML/model/pull/91), [#99](https://github.com/FZKML/model/pull/99), [#114](https://github.com/FZKML/model/pull/114), [#124](https://github.com/FZKML/model/pull/124) | Open. Their conflicts with `main` are solved |

The five open ones also merge together. If [#91](https://github.com/FZKML/model/pull/91), [#99](https://github.com/FZKML/model/pull/99) and [#124](https://github.com/FZKML/model/pull/124) are all in, two `ci_report` fixtures have to be
written again.

[#136](https://github.com/FZKML/model/pull/136) repaired the readiness fixture, and `walk.json` is up to date again. The rest of this page is the plan from before
the merges.

## Result

All 46 pull requests from #89 to #134 were merged on top of `main` at `4409df2`.

| Run | Result on Python 3.13 and 3.11 |
|---|---|
| First, 43 pull requests | **1 of 1,793 tests failed**: [#98](https://github.com/FZKML/model/pull/98) and [#117](https://github.com/FZKML/model/pull/117) passed alone and broke a test together |
| Last, all 46, with the author's fix in #98 | 185 schemas, 430 fixtures and 1,814 tests pass, none skipped |

Conflicts were solved and fixtures written again as described below. Opened since: [#135](https://github.com/FZKML/model/pull/135), which merges without a conflict
and was not part of the run.

This was a local copy. Nothing in it was pushed, and it accepts nothing.

## Order

| Merge | Then | Because |
|---|---|---|
| [#91](https://github.com/FZKML/model/pull/91), then [#93](https://github.com/FZKML/model/pull/93) | [#135](https://github.com/FZKML/model/pull/135), [#99](https://github.com/FZKML/model/pull/99), [#118](https://github.com/FZKML/model/pull/118), [#124](https://github.com/FZKML/model/pull/124) | #91 and #93 conflict in `src/ci_collector/README.md` and `__init__.py`: keep both sides. Fixtures of `ci_receipt`, `ci_processed` and `ci_report` need writing again |
| [#106](https://github.com/FZKML/model/pull/106) | [#114](https://github.com/FZKML/model/pull/114) | Conflict in generated files of `tests/fixtures/memory/` only: write them again |
| [#113](https://github.com/FZKML/model/pull/113) | [#125](https://github.com/FZKML/model/pull/125) | The second contains the first |
| [#94](https://github.com/FZKML/model/pull/94), [#100](https://github.com/FZKML/model/pull/100) | [#131](https://github.com/FZKML/model/pull/131) | The second contains both |
| [#117](https://github.com/FZKML/model/pull/117) | [#123](https://github.com/FZKML/model/pull/123) | The second contains the first |
| [#94](https://github.com/FZKML/model/pull/94) | [#130](https://github.com/FZKML/model/pull/130) | `readiness/status-frozen` needs writing again |
| [#122](https://github.com/FZKML/model/pull/122) | A small change by #1 | [`walk.json`](walk.json) gets one more refusal reason, `inventory_evidence_dropped`. No test compares it |
| All others | | No conflict found |

To write fixtures again on a branch that has taken in `main`:

```bash
PYTHONPATH=src:.:tests python3 tools/fixtures.py --write
```

Read the difference before committing it. Only digests and versions should change.

After #91, #93 and #99 are on `main`, #27 publishes a new matrix. In the local copy its cases passed for c01, c03,
c06, c07, c08 and c12 in the collector, and for c02, c04, c05, c09, c10 and c11 in the separate, switched-off code of
#118. **Those six stay open** under the owner's decision of 2026-12-25.

## What the open work changes

| Area | Pull requests | A gap it closes | What stays open |
|---|---|---|---|
| Sources and rights (#3 to #10) | [#90](https://github.com/FZKML/model/pull/90), [#95](https://github.com/FZKML/model/pull/95), [#98](https://github.com/FZKML/model/pull/98), [#103](https://github.com/FZKML/model/pull/103), [#109](https://github.com/FZKML/model/pull/109), [#111](https://github.com/FZKML/model/pull/111), [#115](https://github.com/FZKML/model/pull/115) | Reinstating one use of a source brought back others | The real register, folder and originals |
| Programme (#1) | [#129](https://github.com/FZKML/model/pull/129) | Each L0 requirement had no list of what exactly is missing | Everything on that list |
| Review and verdicts (#6, #24) | [#117](https://github.com/FZKML/model/pull/117), [#122](https://github.com/FZKML/model/pull/122), [#123](https://github.com/FZKML/model/pull/123) | Asking again without the failed run could end in `PASS` | A person as reviewer |
| Models (#11, #19, #39, #40) | [#107](https://github.com/FZKML/model/pull/107), [#113](https://github.com/FZKML/model/pull/113), [#116](https://github.com/FZKML/model/pull/116), [#119](https://github.com/FZKML/model/pull/119), [#125](https://github.com/FZKML/model/pull/125) | Two builds with other tokenizer settings could share a digest | Rights, approval, a host, and a baseline model |
| Index, retrieval, memory (#13 to #18) | [#92](https://github.com/FZKML/model/pull/92), [#101](https://github.com/FZKML/model/pull/101), [#104](https://github.com/FZKML/model/pull/104), [#106](https://github.com/FZKML/model/pull/106), [#110](https://github.com/FZKML/model/pull/110), [#114](https://github.com/FZKML/model/pull/114) | A memory outlived the test receipt it relied on | Unseen questions. Real signatures |
| CI evidence (#25 to #27, #41) | [#89](https://github.com/FZKML/model/pull/89), [#91](https://github.com/FZKML/model/pull/91), [#93](https://github.com/FZKML/model/pull/93), [#99](https://github.com/FZKML/model/pull/99), [#105](https://github.com/FZKML/model/pull/105), [#112](https://github.com/FZKML/model/pull/112), [#118](https://github.com/FZKML/model/pull/118), [#124](https://github.com/FZKML/model/pull/124), [#135](https://github.com/FZKML/model/pull/135) | A retry that began while the collector was reading was missed | Products do not publish the ids and files needed |
| Core and OS assurance (#29 to #31, #33 to #36, #42) | [#96](https://github.com/FZKML/model/pull/96), [#97](https://github.com/FZKML/model/pull/97), [#102](https://github.com/FZKML/model/pull/102), [#108](https://github.com/FZKML/model/pull/108), [#120](https://github.com/FZKML/model/pull/120), [#121](https://github.com/FZKML/model/pull/121), [#126](https://github.com/FZKML/model/pull/126), [#127](https://github.com/FZKML/model/pull/127), [#128](https://github.com/FZKML/model/pull/128) | An unsafe change in a pasted assembly file was not seen | The reference board. Independent review of unsafe code |
| Evaluation and levels (#37, #38, #43) | [#94](https://github.com/FZKML/model/pull/94), [#100](https://github.com/FZKML/model/pull/100), [#131](https://github.com/FZKML/model/pull/131), [#130](https://github.com/FZKML/model/pull/130) | A verdict could satisfy a score requirement whatever the scorecard said | Thresholds, fresh tasks by someone outside, custody |

The middle column names one example per area, as its author describes it. The pull requests list the rest.

## Not covered by any pull request

| Issue | Why |
|---|---|
| #2 | Waits for the owner: DCO, licence, ADRs ([decisions](decisions.md)) |
| #12, #21, #22 | Nothing more to run until a host is chosen and the threat review is done |
| #20, #23 | Need real approvals by people |

## Commits tested

#89 `9020f7e`, #90 `96ef2f7`, #91 `4ddf70b`, #92 `16515a9`, #93 `95936bb`, #94 `e77f732`, #95 `a642008`, #96
`f7d9daa`, #97 `74e0f3a`, #98 `f7890cf`, #99 `f8835c1`, #100 `21f8682`, #101 `1d955b7`, #102 `c390fe9`, #103
`f075be4`, #104 `046592b`, #105 `ff81672`, #106 `b0e8b1b`, #107 `d3967a4`, #108 `26afc17`, #109 `847c386`, #110
`a81198d`, #111 `cde10f4`, #112 `29c3203`, #113 `628ddd1`, #114 `1a32e97`, #115 `90f4fad`, #116 `49d765c`, #117
`df4daf1`, #118 `1d9bcff`, #119 `5e4c36d`, #120 `8bd7c63`, #121 `c750ae3`, #122 `545dbb4`, #123 `f704cf9`, #124
`ea57750`, #125 `8c67568`, #126 `ea8b4e1`, #127 `1b896d3`, #128 `210930c`, #129 `9437042`, #130 `b983714`, #131
`7e74ab6`, #132 `2ca8be3`, #133 `c312379`, #134 `b7e23df`.
