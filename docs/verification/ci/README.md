# Independent tests of the INT-CI24 controls (#27)

Twelve controls a CI evidence collector must satisfy, and tests for each in `tests/ci_controls/`. They
were written from the text of #27, before any collector (#26) was published, and share no code or
fixture with one.

**Status: one collector tested, not accepted.** See [results](results.md): 6 controls
passed, 0 failed, 6 are not assessed.

| Id | Control | What the cases show |
|---|---|---|
| c01 | Redirect and credential isolation | The token stays with the first origin: not another host, port, subdomain or lookalike. No downgrade, no loop |
| c02 | Trusted digest admission | Only a full digest from trusted metadata admits bytes. The sender's own digest never does |
| c03 | Bounded streaming download | Reading stops at the limit, whatever `Content-Length` says. A short body is refused |
| c04 | Safe bounded decompression | Bombs, understated sizes, too many members, escaping paths, links, repeated names, damage |
| c05 | Redaction before persistence | No write ever holds a marker, even one split between chunks. The rest is kept |
| c06 | Transactional checkpoints and replay | The process is killed after every executed line, then run again |
| c07 | Strict UTF-8 and closed schema | Bad bytes, unknown and repeated keys, trailing data |
| c08 | Exact attribution | Each of repository, commit, workflow, run, attempt, job and artifact alone breaks the match. So does an artifact that is not there |
| c09 | Telemetry failure isolation | The source job's exit code survives a reporter that breaks, times out or exits |
| c10 | Stable unique assertion ids | Same id in any order and with a new message. Different assertions never collide |
| c11 | Semantic fixture validation | Well-formed results that contradict the fixture or themselves are refused |
| c12 | Exact patch binding | Base, head and patch digest all match. No branch names or short ids |

## Connecting a collector

Subclass `Subject` in `tests/ci_controls/interface.py` and forward each call. Raise `Refused` only for the
collector's own refusals. **An adapter must not add a check**, or the collector gets credit for a
protection it lacks. Leave out what the collector does not offer: the control then reads
`NOT_ASSESSED`.

Set `sources` to the files that run during `collect`, so that c06 can place its crashes.

## Reading the matrix

`matrix(…)` seals a `verdict.control_matrix` with the input, expected and observed digest of every case.

- One failed case fails its control, and one failed control makes the outcome `FAIL`.
- One missing case leaves its control `NOT_ASSESSED`.
- With twelve passes the outcome is still `NO_DECISION`: acceptance belongs to the verifier (#24) and a
  reviewer (#6). There is no total and no score.

## Can these tests fail?

Yes. `doubles.py` holds one small reference that passes all 96 cases and 59 broken versions. Every case is
failed by at least one of them, and `tests/test_ci_controls.py` checks that. A broken version fails its
own control and no other, except that c01 and c03 share the download.

## Limits

- Who wrote them: an AI session run by the same person as the collector's. That separates the work, not
  the controllers, so it is not independent acceptance under #6.
- Offline and synthetic. Real GitHub redirects, tokens and logs are not covered.
- c06 kills the process, not the machine. Loss of power before data reaches the disk is not tested.
- c09 covers a reporter that raises or exits, not one that never returns.
