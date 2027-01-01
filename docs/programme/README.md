# Programme record (#1)

Where all 43 issues stand, what was tested together, and what is missing before anything can qualify.
State of `main` at `6814bc4` on 2026-12-25. A newer commit needs a new run.

The [operational owner decision requests](operational-owner-decisions.md) specify the responses required before private data,
a real model, an execution host, training, or serving can enter the programme.

**Newer:** [`status.md`](status.md) is generated from GitHub and the history, and goes before the table below where they differ.

**Everything is merged, and nothing qualifies. L0 is blocked and L1 to L5 are unqualified.** All 43 issues stay
open: merging is not acceptance. Almost everything was tested on invented data only, and no independent person has reviewed any of it.

## Issues

"What exists" means code and tests, not acceptance. The commit is the one that was tested; all are in `main`.

| Issue | Pull request | Commit | What exists | What is still missing |
|---|---|---|---|---|
| [#1](https://github.com/FZKML/model/issues/1) | [#74](https://github.com/FZKML/model/pull/74) | `41a60da` | This record | Every row below |
| [#2](https://github.com/FZKML/model/issues/2) | [#44](https://github.com/FZKML/model/pull/44) | `4b54b37` | Shared records, ledger, checks | Owner decides DCO, licence and ADRs 0001 and 0002 |
| [#3](https://github.com/FZKML/model/issues/3) | [#48](https://github.com/FZKML/model/pull/48) | `fd2fc15` | History reconstruction, synthetic rows | **Blocked:** no session can read the original package |
| [#4](https://github.com/FZKML/model/issues/4) | [#51](https://github.com/FZKML/model/pull/51) | `a654d9b` | Import procedure, synthetic rows | **Blocked:** the owner has not located or confirmed the register |
| [#5](https://github.com/FZKML/model/issues/5) | [#45](https://github.com/FZKML/model/pull/45) | `511be03` | Trust planes, capabilities, incidents | The private historical threat matrix is not mapped |
| [#6](https://github.com/FZKML/model/issues/6) | [#58](https://github.com/FZKML/model/pull/58) | `d21897d` | Reviewer register and review rules | **All 13 review domains have no reviewer** |
| [#7](https://github.com/FZKML/model/issues/7) | [#50](https://github.com/FZKML/model/pull/50) | `a7721b4` | Archive catalogue, synthetic folders | **Blocked:** the real Drive folder is not catalogued |
| [#8](https://github.com/FZKML/model/issues/8) | [#46](https://github.com/FZKML/model/pull/46) | `395aa01` | Source identity | A blocked identity has no way back yet |
| [#9](https://github.com/FZKML/model/issues/9) | [#49](https://github.com/FZKML/model/pull/49) | `0c9a458` | Rights engine | A rights owner must review the decision table |
| [#10](https://github.com/FZKML/model/issues/10) | [#52](https://github.com/FZKML/model/pull/52) | `f27462a` | Quarantine and rollback | Nothing real was acquired |
| [#11](https://github.com/FZKML/model/issues/11) | [#53](https://github.com/FZKML/model/pull/53) | `5477d04` | Model manifest | No real model was described |
| [#12](https://github.com/FZKML/model/issues/12) | [#77](https://github.com/FZKML/model/pull/77) | `bee4836` | Parsers, in the calling process | Needs a contained worker (#21, #22). |
| [#13](https://github.com/FZKML/model/issues/13) | [#47](https://github.com/FZKML/model/pull/47) | `45d1811` | Static index of Core and OS | Independent review of the index |
| [#14](https://github.com/FZKML/model/issues/14) | [#63](https://github.com/FZKML/model/pull/63) | `e77ddbf` | Links from specifications to code | Core code and proofs were not run |
| [#15](https://github.com/FZKML/model/issues/15) | [#55](https://github.com/FZKML/model/pull/55) | `73e35ba` | Literature catalogue | Every paper in it is invented |
| [#16](https://github.com/FZKML/model/issues/16) | [#54](https://github.com/FZKML/model/pull/54) | `55d106d` | Claims and evidence | Real signatures instead of the HMAC stand-in |
| [#17](https://github.com/FZKML/model/issues/17) | [#56](https://github.com/FZKML/model/pull/56) | `f0c7ca1` | Cited retrieval under access rules | An unseen question set, and a model |
| [#18](https://github.com/FZKML/model/issues/18) | [#57](https://github.com/FZKML/model/pull/57) | `27d5983` | Memory admission and withdrawal | An independently witnessed recovery drill |
| [#19](https://github.com/FZKML/model/issues/19) | [#79](https://github.com/FZKML/model/pull/79) | `fcbd320` | Inference gateway, mock provider | No backend was started or measured. |
| [#20](https://github.com/FZKML/model/issues/20) | [#75](https://github.com/FZKML/model/pull/75) | `42a2ee0` | Capability broker | It confines nothing by itself. |
| [#21](https://github.com/FZKML/model/issues/21) | [#76](https://github.com/FZKML/model/pull/76) | `22451b4` | Worker specification, mock runner | Execution is disabled until a threat review. |
| [#22](https://github.com/FZKML/model/issues/22) | [#80](https://github.com/FZKML/model/pull/80) | `cfa7d2d` | Comparison of isolation options | Nothing measured. Owner picks a host. |
| [#23](https://github.com/FZKML/model/issues/23) | [#78](https://github.com/FZKML/model/pull/78) | `54c6a7c` | Repair history and patch capture | Tests that were weakened are left to the reviewer |
| [#24](https://github.com/FZKML/model/issues/24) | [#59](https://github.com/FZKML/model/pull/59) | `50bfb5e` | Verifier | Independent review. Fixes are in [#73](https://github.com/FZKML/model/pull/73) |
| [#25](https://github.com/FZKML/model/issues/25) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Sanitized CI sidecars | Products do not publish the ids these need |
| [#26](https://github.com/FZKML/model/issues/26) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Read-only CI collector | The rules in force when Core ran are unknown |
| [#27](https://github.com/FZKML/model/issues/27) | [#71](https://github.com/FZKML/model/pull/71) | `6b7f9a0` | Twelve controls, run on #62 | **9 of 12 controls not assessed** |
| [#28](https://github.com/FZKML/model/issues/28) | [#64](https://github.com/FZKML/model/pull/64) | `eea602b` | Privacy claim checks | No real accountant output was used |
| [#29](https://github.com/FZKML/model/issues/29) | [#65](https://github.com/FZKML/model/pull/65) | `0b1e6ec` | Exact arithmetic grading | No signed domain review. Core was not run |
| [#30](https://github.com/FZKML/model/issues/30) | [#66](https://github.com/FZKML/model/pull/66) | `8f08dd5` | Formal tool adapters, mock output | No checker ran |
| [#31](https://github.com/FZKML/model/issues/31) | [#67](https://github.com/FZKML/model/pull/67) | `9209320` | Environment and rerun records | Nothing was rebuilt or rerun |
| [#32](https://github.com/FZKML/model/issues/32) | [#68](https://github.com/FZKML/model/pull/68) | `823db1b` | Matched experiments | All values come from a formula |
| [#33](https://github.com/FZKML/model/issues/33) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Unsafe Rust classification | No real difference was reviewed independently |
| [#34](https://github.com/FZKML/model/issues/34) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Build, emulated and physical boot | No real boot was classified |
| [#35](https://github.com/FZKML/model/issues/35) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Kernel isolation evidence | Every OS isolation control is `UNKNOWN` |
| [#36](https://github.com/FZKML/model/issues/36) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Native against hosted parity | No native record exists |
| [#37](https://github.com/FZKML/model/issues/37) | [#61](https://github.com/FZKML/model/pull/61) | `fff0b80` | Separation of evaluator answers | Someone independent must hold the answers and write fresh tasks |
| [#38](https://github.com/FZKML/model/issues/38) | [#69](https://github.com/FZKML/model/pull/69) | `a8414be` | Scoring and 150-task blueprint | No task exists. Four categories have no threshold |
| [#39](https://github.com/FZKML/model/issues/39) | [#70](https://github.com/FZKML/model/pull/70) | `a1e82e6` | Route comparison, mock providers | No model was approved or run |
| [#40](https://github.com/FZKML/model/issues/40) | [#81](https://github.com/FZKML/model/pull/81) | `e512ab8` | Cost per accepted result | Nothing real was measured. |
| [#41](https://github.com/FZKML/model/issues/41) | [#62](https://github.com/FZKML/model/pull/62) | `ba97f05` | Release traceability | Neither product has a release |
| [#42](https://github.com/FZKML/model/issues/42) | [#82](https://github.com/FZKML/model/pull/82) | `e4df18e` | Optional remote evidence, simulated | Recommended no-go; the owner decides. |
| [#43](https://github.com/FZKML/model/issues/43) | [#72](https://github.com/FZKML/model/pull/72) | `8660354` | Qualification ledger | L0 is blocked and L1 to L5 are unqualified |

## Tested together

`main` at `6814bc4`, tree `af1d6d1198a2b01063671898acd0463f3c88ac55`, on Python 3.13 and 3.11:

| Check | Result |
|---|---|
| Schemas | 135 checked, 0 problems |
| Tests | 1,234 passed, none skipped |
| Fixtures | 347 checked, 0 problems |
| `tools/check.py` as a whole | All checks passed |
| [`walk.py`](walk.py) | Output equals [`walk.json`](walk.json) |

CI passes on this commit too. Some pull requests were first merged into side branches that never led to `main`;
[#83](https://github.com/FZKML/model/pull/83) brought them in. All 43 pull requests, #44 to #86, are now contained.

## Core and OS, kept apart

`walk.py` takes one invented question per product from source to verdict, then changes an input. Evidence for
one product never counts for the other.

| | Core | OS |
|---|---|---|
| Question | Is checked addition specified and cited? | Did the kernel reach its boot milestones? |
| Verdict in the walk | Synthetic `PASS` | Synthetic `PASS`, for the emulated boot only |
| Then | `main` moves, or the rights are withdrawn: the verdict stops, `artifact_withdrawn` | The boot record is revoked: the verdict stops, `artifact_withdrawn` |
| Refused | Citing a withdrawn source | Emulated or hosted runs as physical evidence, and an emulator named as a board |
| Real evidence so far | CI run 51511689797, metadata only: 5 of 5 jobs succeeded. Outcome `NO_DECISION` | CI run 51461571494, metadata only, read by the session of #26 and not repeated here: 14 of 15 jobs succeeded, the hosted baseline was skipped. Outcome `NO_DECISION` |
| Qualification | None | None |

To repeat the walk:

```bash
PYTHONPATH=src:.:tests python3 docs/programme/walk.py
```

## Defects found between modules

AI agents attacked most modules. Each defect went to its session with a script that
reproduces it. "Retested" means the same script was run again on the merged tree.

| Area | Example | State |
|---|---|---|
| #5, #8, #9, #10 | A revoked reviewer could reinstate a withdrawn permission | Fixed, retested. One repository under two owners is now a conflict |
| #7, #13, #15 to #18 | Memory stayed readable after its evidence was withdrawn | Fixed, retested |
| #12, #40 | A permission to index was accepted for parsing | Fixed, retested |
| #23 | A repair proposal whose own record was revoked could still be approved | Fixed, retested |
| #25, #26, #33 to #36 | Unsafe code behind a `cfg` on a parameter was missed | Fixed, retested |
| #28, #32 | Withdrawing losing runs hid a negative result | Fixed, retested |
| #6, #24, #37 to #39, #43 | An owner could use a reviewer from their own side | Fixed in #73, tested by their author only |
| #6 with #18 | Memory admission did not see a conflict of interest between reviewer and author | Fixed, retested with the real register. For a summary only its own author is checked, not the authors of the lessons in it |
| #5 with #6, #24, #43 | A moved function broke three modules | Fixed |

## Decisions only the owner can make

[`decisions.md`](decisions.md) has the facts, options, consequences and a proposal for each.

1. Appoint real, independent reviewers for the 13 domains (#6). Nothing can pass before this.
2. Locate and confirm the research register (#4), and give someone access to the private originals (#3, #7, #5).
3. Decide the DCO, the licence and ADRs 0001 and 0002 (#2). No commit by an agent is signed off,
   and those commits are now in `main`.
4. Decided on 2026-12-25 (#27): c02, c04, c05, c09, c10 and c11 stay open until a component downloads artifacts
   or logs, and that component must pass them. There is no "not applicable". The collector has passed the other six since.
5. Set thresholds for research accuracy, privacy and security, Rust and OS evidence, and regression detection
   (#38). While one is missing, no level can be met.
6. Name someone outside engineering to write the fresh tasks and hold the answers (#37, #38).
7. Choose an execution host (#22), and approve any model before it is run (#19, #39).
8. Confirm the 22 readiness requirements in `src/readiness/criteria.json` (#43).

## Deferred

| Scope | Why | Who can lift it |
|---|---|---|
| Running real workers, parsers or models | No contained host, no approved model | Owner, after the threat review of #21 |
| Physical board evidence | No board was measured | Owner |
| Remote evidence storage (#42) | Recommended no-go: key custody and deletion are unsolved | Owner |
| Closing #1 | It stays open through qualification | Owner |

## Limits

The matrix, the tests and the attacks were made by AI sessions run by one person. **That is not independent
review or scientific or cryptographic certification.**
