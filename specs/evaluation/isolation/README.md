# Evaluator isolation (#37)

Keeps answers away from whatever is being tested, and makes a leak end the run. Code:
`src/eval_isolation/`. Schemas: `schemas/eval_request/`.

**No real task or answer exists here. Tests use toy tasks that are public on purpose.**

## The 50 historical Agent 03 tasks

They were visible to engineering sessions, so they are **exposed: regression checks only, never
qualification**. `eval_request.exposure` has no value that says otherwise. The private answer archive was
not opened or requested for this work, and must not be imported into custody.

`regression()` seals one pass over an exposed set. It names tasks by number, says which checks broke since the
last pass, and is a different kind of record from a run receipt, so the scorecard (#38) refuses it.

## Who holds what

| Role | May | May not |
|---|---|---|
| Author | Register a set: prompts, answers, rubric | Share a controller with the candidate |
| Custodian | Open and close a run | Share a controller with the candidate |
| Runner | Fetch one prompt at a time | Read an answer, or share a controller with the author or scorer |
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

1. Write new tasks in a private file outside Git, mode 0600. `read_tasks()` adds a random canary to each answer.
2. `screen()` them against every earlier task text, exposed ones included. Forty percent shared five-word spans
   is a duplicate, and so is an answer of 16 letters or more that was used before. Findings are positions and codes.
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
| A canary turns up in a candidate's output | The output is refused and not kept. `VOID`, `canary_in_output`, and the task is retired |
| `witnessed()`: someone on the candidate's side saw the set another way | `VOID`, `candidate_saw_answers`. That side can never be a candidate for the set |
| A prompt, or an answer long enough to recognize, turns up in Git, an index, memory or training data | The same |

A forged request is logged but cannot end a run, or anyone could.

## Rotation

- A set is used once per controller. Delivery counts as exposure, whatever happens afterwards.
- One retired task retires its set. Register a new one with the next `rotation` and `replaces`.
- Scores from a void run are withdrawn. The scorecard (#38) refuses them, and #43 freezes on it.
- Retired tasks can become regression checks. They never return to a blind set.

## Fresh tasks

A set is blind only if nobody on the candidate's side wrote it, scored it or saw it. The code can refuse what it is
told about. It cannot know what it is not told, so `witnessed()` must be called for every known exposure.

Generated practice tasks carry the mark `[fzkml-development-task]`. They are public, and registration refuses them.

**The tasks themselves must be written by people the candidate's owner does not control.** No such person is
appointed, so no blind set exists.

## Audit

Each action and refusal is a link in a hash chain. The head is in every receipt, so
`verify_audit(contains=head)` shows later whether entries were cut off.

## Limits

- Canaries are found respaced, recased, reversed, in full-width letters, with accents, or with look-alike letters from
  Cyrillic, Greek and digits. Also in hex, base32, base64, ROT13 or decimal character codes, with web, JSON or percent
  escapes, and split over neighbouring entries. Anything compressed, encrypted or encoded twice is not found.
- Reworded copies below the threshold, translations and paraphrased answers are not found. Neither are
  leaks in channels nobody scans.
- A short answer without its canary is too common to search for.
- The file is not encrypted, and whoever holds it can replace all of it.
- Nobody has been appointed author, custodian or scorer. A blind trial needs people the candidate's owner
  does not control.

## Private family screening and scored snapshots

For a family-aware registration, the evaluator signs the sorted tasks and rubric together with a
`families` mapping from each private task ID to its known family ID. Supply the same mapping
to `Custody.register(..., families=...)` and pass known public, tuning or exposed families in
`prior_families`. A family may cover several tasks within one set. Custody reserves a keyed
family token for that set, including after contamination. A later set must use new families.
This check complements prompt and answer screening. Its coverage depends on the evaluator's
catalogue and supplied family assignments. Existing registrations without family metadata retain
their commitment format.

Custody records the digest of each issued closing receipt. `outcomes_for(receipt)` checks that exact
receipt, the audit chain and the grading snapshot in one transaction. Later grading requires a new
receipt. Contamination voids existing snapshots. An older custody database needs a fresh closing
receipt before this entry point can read outcomes.
