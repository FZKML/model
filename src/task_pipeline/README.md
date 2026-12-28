# Rehearsal of brokered tasks (#145)

Answers: **do the broker, the worker, the parser and the patch checks work together, and is nothing left over
when one of them fails?** It has two parts, and neither runs anything real or changes a repository:

- `Pipeline` parses one synthetic source in a mock worker and tries one edit in a disposable copy.
- `Proposing` takes planned work through a disposable copy and its tests to a proposal and pull request text.

[Acceptance criteria and evidence](acceptance.md) for #12, #20, #21, #22, #23 and #145.

## Parsing and trying an edit

| State | Meaning | Who decided |
|---|---|---|
| `REQUESTED` | Source, job, worker settings, edit, lease and base commit are bound by digest | `Pipeline.request` |
| `GRANTED` | The broker allowed exactly this job under this lease | Broker, bound by `grant` |
| `STARTED` | Written before the source is read | `run` |
| `COLLECTED` | The worker is gone and its result was checked. A second time: the edit was captured | Parser, patch checks |
| `DESTROYED` | Worker, copy and lease are gone. `outcome` says how it went | `run` or `recover` |

Every step is a revision of one `pipeline.task` record. `worker_run`, `parser_run`, `document` and `change` name
the evidence, so that someone else can check it. `succeeded` carries `NO_DECISION`: the rehearsal went through,
and whether the result is right is for an independent verifier.

A lease must allow both `run_worker`, with the profile `document_parsing`, and `propose_patch`. It serves one task.
The holder signs the order that gives it back in advance, and `run` uses it however the task ends.

## Proposing planned work

Someone with a read-only lease writes a plan (`patches.make_plan`). It decides the kind of work and with that what has to
be shown: a repair, a feature with its tests first, a refactoring, documentation or a dependency update.

| State | Meaning |
|---|---|
| `STARTED` | Plan, edit, lease and base commit are bound. Written before the copy is opened |
| `CAPTURED` | The edit was made in the copy and is within the lease. `show` now gets the trees that need a test run |
| `SUBMITTED` | The patch checks recorded their proposal. A second time: the text was written |
| `DESTROYED` | Copy and lease are gone. `outcome` says how it went |

`show` returns the test evidence and the broker's decision for exactly this change. Only after success does `run` return
the proposal, its diff and the text, and the proposal stays open for an independent reviewer. After any
failure all three are missing, and a proposal that was already written is withdrawn. Nothing is pushed or opened.

A path outside the lease ends the task before anything is written there. A link in the repository becomes a plain
file in the copy, so it leads nowhere. If a tool adds or changes files while the tests run, the proposal is refused.

## When something goes wrong

- A real source or a real backend is refused before anything is read or recorded.
- Every other failure ends in `DESTROYED` with its reason. No document is returned, not even a good one if only the
  edit failed, so there is nothing to index.
- If the worker, the copy or the lease cannot be removed, the task stays open and `run` raises. The paths stay
  closed for others as long as an executor may still be there, also after the lease has expired.
- After an interruption, call `recover` of both parts with the signed orders of the open leases. Each removes what is
  left and closes open tasks as `interrupted`. Neither resumes work, because nobody can say how far the worker got.
- Calling `request`, `grant`, `run` or `recover` again changes nothing. To try again, take a new lease.

## Measured

On 2026-12-27, one task after another, in a cloud container with 4 virtual cores, Python 3.13.18, records on disk.
Each task is one `Pipeline` run with its permissions. **None failed and nothing was left over.**

| | 100 tasks | 1,000 tasks |
|---|---|---|
| Orchestration per task, median | 421 ms | 465 ms |
| 95th percentile | 435 ms | 513 ms |
| Mean of the first tenth, last tenth | 419 ms, 430 ms | 423 ms, 515 ms |
| Inside the mock worker, median | 7 ms | 7 ms |
| Processor time the mock claimed to have used | 100 s | 1,000 s |
| Total orchestration | 42 s | 467 s |
| Size of the records | 5.8 MB | 56 MB |
| `recover` with nothing open, median of 3 | 1 ms | 17 ms |
| `recover` after a kill in the worker, median of 3 | 50 ms | 65 ms |

```bash
PYTHONPATH=src:tests:tools python3 tests/pipeline_support.py 1000
```

What this shows:

- Orchestration costs about half a second per task, mostly for checking schemas and digests, and for git.
- It grew by about a fifth over 1,000 tasks, because some lookups read more as the records grow.
- Recovery takes far less time than one task, and grows slowly.

What it does not show: how long a real worker takes, or what it uses. The mock claims one processor second for each run and
uses almost none. Its 7 ms include the broker's checks while it runs. This was one run on one machine that others may
share, without tasks at the same time, and `Proposing` was not measured.

## What the mock cannot show

- **Isolation.** The mock worker is Python code in the test process. It could read any file and use the network.
- Limits on processor, memory, processes and disk. The mock reports numbers, and the runner believes them.
- That a killed guest is gone, or that nothing survives in memory, on disk or in firmware.
- That the worker started from the image that was signed.
- Hostile input. All sources are synthetic, and tests only block connections made from Python.

These need the host and the measurements of #22, and a review by someone who built none of it.

## Other limits

- One task at a time for each runner. Two tasks can both be granted, and then run one after the other.
- Call `recover` only when no other process works in the same directory. It is refused while a worker runs. Otherwise it
  deletes the copy of a proposal in progress, which then fails.
- Plan, edit and test outcomes are given by the caller. No model writes them here, and no test of a repository is run.
- If nobody can say whether an executor stopped and recovery is impossible, governance has to confirm it (#20).
