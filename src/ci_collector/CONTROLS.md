# How far each control of #27 has come (#26)

The producer's own account, 2026-12-25. **It qualifies nothing.** The matrix that counts is made by #27 and is in
[results.md](../../docs/verification/ci/results.md): 3 passed, 0 failed, 9 not assessed, `NO_DECISION`.

| Control | Executable cases (#27) | Run against real collector code | Used by the collector | Still needed |
|---|---|---|---|---|
| c01 Redirects and credentials | 8 | By the producer | Yes, after [#91](https://github.com/FZKML/model/pull/91) | Independent run and review |
| c02 Trusted digest | 8 | By the producer | **No**, switched off | Owner's decision to use it, then as c01 |
| c03 Bounded download | 7 | By the producer | Yes, after [#91](https://github.com/FZKML/model/pull/91) | Independent run and review |
| c04 Bounded unpacking | 12 | By the producer | **No**, switched off | As c02 |
| c05 Redaction | 5 | By the producer | **No**, switched off | As c02 |
| c06 Checkpoints and replay | 3 | By #27, and by the producer | Yes | Review, and a new run after these changes |
| c07 UTF-8 and closed schema | 12 | By #27, and by the producer | Yes | As c06 |
| c08 Exact attribution | 10 | By #27, and by the producer | Yes | As c06 |
| c09 Telemetry isolation | 6 | By the producer | **No**, switched off | As c02 |
| c10 Assertion ids | 7 | By the producer | **No**, switched off | As c02, and products that publish ids |
| c11 Fixture meaning | 8 | By the producer | **No**, switched off | As c02 |
| c12 Exact patch | 8 | By the producer | Yes, after [#93](https://github.com/FZKML/model/pull/93) | Independent run and review |

"By the producer" means: on 2026-12-25 all six open branches of #26, #25 and #41 were merged in a scratch copy, and the 94
cases ran through an adapter that the author of the code wrote. All 94 passed. The adapter is not in the repository, because an
adapter by the producer proves little: #27 has its own.

What no control shows, passed or not:

- That a job did what its name says, or that a result is scientifically, cryptographically or privately sound.
- Anything about hardware.
- Behaviour against live GitHub redirects, artifacts or logs. The cases are offline and synthetic.
