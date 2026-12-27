# How the collector relates to the controls of #27 (#26)

The producer's own account, 2026-12-27. **It qualifies nothing.** The results that count are made by #27 and are in
[results.md](../../docs/verification/ci/results.md). They are not repeated here, so that they cannot differ.

| Control | Code | Used by the collector | Still needed |
|---|---|---|---|
| c01 Redirects and credentials | `download.py` | Yes | Independent review |
| c02 Trusted digest | `evidence.admit` | **No**, switched off | Owner's decision to use it, then a run on the component that does, and review |
| c03 Bounded download | `download.py` | Yes | Independent review |
| c04 Bounded unpacking | `evidence.expand` | **No**, switched off | As c02 |
| c05 Redaction | `evidence.persist` | **No**, switched off | As c02 |
| c06 Checkpoints and replay | `journal.py` | Yes | Independent review |
| c07 UTF-8 and closed schema | `fzkml_common.load`, `schemas/ci_receipt/` | Yes | Independent review |
| c08 Exact attribution | `collect.py`, `decide.py` | Yes | Independent review |
| c09 Telemetry isolation | `evidence.finish` | **No**, switched off | As c02 |
| c10 Assertion ids | `evidence.identify` | **No**, switched off | As c02, and products that publish ids |
| c11 Fixture meaning | `evidence.match` | **No**, switched off | As c02 |
| c12 Exact patch | `patch.py`, `decide.py` | Yes | Independent review |

A switched-off function that passes its cases does not close its control. See [EVIDENCE.md](EVIDENCE.md).

What no control shows, passed or not:

- That a job did what its name says, or that a result is scientifically, cryptographically or privately sound.
- Anything about hardware.
- Behaviour against live GitHub redirects, artifacts or logs. The cases are offline and synthetic.
