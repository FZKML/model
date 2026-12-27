# Rehearsal of one brokered task (#145)

Answers: **do the broker, the worker, the parser and the patch checks work together, and is nothing left over
when one of them fails?** It parses one synthetic source in a mock worker, tries one edit in a disposable copy,
and records each step. It does not run anything real, change a repository or submit a proposal.

## Steps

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

## When something goes wrong

- A real source or a real backend is refused before anything is read or recorded.
- Every other failure ends in `DESTROYED` with its reason. No document is returned, not even a good one if only the
  edit failed, so there is nothing to index.
- If the worker, the copy or the lease cannot be removed, the task stays open and `run` raises.
- After an interruption, call `recover` with the signed orders of the open leases. It removes what is left and closes
  open tasks as `interrupted`. It never resumes work, because nobody can say how far the worker got.
- Calling `request`, `grant`, `run` or `recover` again changes nothing. To try again, take a new lease.

## Measured

100 tasks one after another on 2026-12-27, in a cloud container with 4 virtual cores at 2.1 GHz, Python 3.13, records on
disk: **none failed and nothing was left over**. Median 0.78 s, 95th percentile 0.87 s, 78 s in total. The first ten
took 0.70 s each and the last ten 0.81 s, so the time hardly grows with the number of records. This includes
preparing the permissions of each task.

```bash
PYTHONPATH=src:tests:tools python3 tests/pipeline_support.py 100
```

Most of that is checking signatures, schemas and digests, and git. It says nothing about how long a real worker takes.

## What the mock cannot show

- **Isolation.** The mock worker is Python code in the test process. It could read any file and use the network.
- Limits on processor, memory, processes and disk. The mock reports numbers, and the runner believes them.
- That a killed guest is gone, or that nothing survives in memory, on disk or in firmware.
- That the worker started from the image that was signed.
- Hostile input. All sources are synthetic, and tests only block connections made from Python.

These need the host and the measurements of #22, and a review by someone who built none of it.

## Other limits

- One task at a time for each runner. Two tasks can both be granted, and then run one after the other.
- If the process dies between the broker's decision and the first record of the worker, the paths stay closed until
  the lease would have ended.
- The edit is given by the caller. No model writes it here.
