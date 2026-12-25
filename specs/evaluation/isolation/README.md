# Evaluator isolation (#37)

Keeps answers away from whatever is being tested, and makes a leak end the run. Code:
`src/eval_isolation/`. Schemas: `schemas/eval_request/`.

**No real task or answer exists here. Tests use toy tasks that are public on purpose.**

## The 50 historical Agent 03 tasks

They were visible to engineering sessions, so they are **exposed: regression checks only, never
qualification**. `eval_request.exposure` has no value that says otherwise. The private answer archive was
not opened or requested for this work, and must not be imported into custody.

## Who holds what

| Role | May | May not |
|---|---|---|
| Author | Register a set: prompts, answers, rubric | Share a controller with the candidate |
| Custodian | Open and close a run | Share a controller with the candidate |
| Runner | Fetch one prompt at a time | Read an answer |
| Candidate | Submit one output per prompt | Read an answer |
| Scorer | Read the answer after the output exists, then grade | Share a controller with the candidate |

Custodian, runner, candidate and scorer are four different principals. Every action is a signed
`eval_request.access`, usable once, and bound to the digest of the content that goes with it.

## Where things are

| Data | Place | Public |
|---|---|---|
| Prompts, answers, rubric, outputs, item results | Custody file, mode 0600, outside every Git work tree | Never |
| Key for commitments and handles | With the evaluator, apart from that file | Never |
| `commitment`, `receipt`, `exposure` | Anywhere | Yes. Counts and keyed digests only |

The worker, retrieval index, prompts, logs and memory have no route to custody. A process under test must
not be able to open the file: that needs a separate account or machine, which this code cannot create.

## Protocol for one run

1. Write new tasks. Give each answer a random canary of at least 16 characters.
2. Screen them against every earlier task text. Forty percent shared five-word spans is a duplicate.
3. Register the set and publish its commitment **before** the run. It is keyed, so nobody can confirm a
   guessed answer against it.
4. Fix the scoring protocol (#38). Its digest goes into the run.
5. Open the run. It is refused if the candidate's controller has ever been given one of the tasks.
6. Deliver, submit, read, grade, task by task.
7. Scan every channel, then close. Publish the receipt with the audit head.

## What ends a run

| Event | Effect |
|---|---|
| Anyone but the assigned scorer asks for an answer, or the scorer asks too early | `VOID`, `unapproved_answer_read` |
| A canary turns up in any channel | Task retired, every run of its set `VOID`, `contaminated_set` |
| A prompt, or an answer long enough to recognize, turns up in Git, an index, memory or training data | The same |

A forged request is logged but cannot end a run, or anyone could.

## Rotation

- A set is used once per controller. Delivery counts as exposure, whatever happens afterwards.
- One retired task retires its set. Register a new one with the next `rotation` and `replaces`.
- Scores from a void run are withdrawn. The scorecard (#38) refuses them, and #43 freezes on it.
- Retired tasks can become regression checks. They never return to a blind set.

## Audit

Each action and refusal is a link in a hash chain. The head is in every receipt, so
`verify_audit(contains=head)` shows later whether entries were cut off.

## Limits

- Reworded copies below the threshold, translations and paraphrased answers are not found. Neither are
  leaks in channels nobody scans.
- A short answer without its canary is too common to search for.
- The file is not encrypted, and whoever holds it can replace all of it.
- Nobody has been appointed author, custodian or scorer. A blind trial needs people the candidate's owner
  does not control.
