# Engineering memory (#18)

Keeps lessons that were independently verified, and forgets them when anything they rest on is
withdrawn. The default is that nothing is admitted and nothing is readable.

## States

| State | Who can read it | How it moves on |
|---|---|---|
| Scratch | Its author, by key | Never. The author must write a candidate |
| Candidate | Nobody through `read` | `admit`, once every condition below holds |
| Admitted | Readers with a `retrieval` decision covering **every** source above it | Only out, by withdrawal |
| Derived (`embedding`, `cache`, `replica`) | As its parents | Falls with any parent |

A summary says something new, so it is a candidate with parents, not a derived copy.

## What admission needs

All at the same moment:

1. A claim accepted by the claim graph (#16), about the repaired commit and still current.
2. The change: paths and blobs before and after.
3. Two receipts from clean trees: the same command failing before and passing after.
4. A `storage` decision covering every source, for the author at proposal and for the keeper at
   admission.
5. A review of this exact candidate by someone qualified for the domain, who shares no controller and has
   no recorded conflict with the author, **nor with the author of any lesson above it**. Pass the reviewer
   register's (#6) `qualified_for`. **Without one nobody qualifies.**
6. The change is in place: an `observe` of the followed branch, under a day old, shows the repaired blobs.
7. A single-use `admit_memory` capability through the gate (edge `e07`).

For a summary, conditions 1 and 6 apply to every lesson above it, and the texts of those lessons must be there
unchanged.
The reviewer must qualify for the summary's domain and every domain in its source lineage.
This includes intermediate summaries as well as original lessons.

Conditions 1 to 6 are checked before the capability is spent and again in the transaction that admits. A
change in between costs the capability and admits nothing.

Raw logs, credentials, held-out tasks and long texts are refused. The held-out list holds digests, so
only exact copies of a text, paragraph or line are caught.

## Who may review a summary (#143)

`lineage.trace` visits everything above an item once, in the ledger, and collects every author.

| Situation | Refused with |
|---|---|
| The reviewer shares a controller with any author, now or at any time | `reviewer_not_independent` |
| A conflict with any author is recorded, or an appointment for any required domain is missing, over or revoked | `reviewer_not_qualified` |
| An author is not enrolled | `unknown_principal` |
| A lesson above it is unknown, was never admitted or is withdrawn | `unknown_item`, `parent_not_admitted`, `withdrawn` |
| The claim of a lesson above it was replaced or has expired | `claim_superseded`, `claim_expired` |
| The text of a lesson above it is missing or edited | `parent_missing`, `content_mismatch` |
| An item is its own ancestor | `lineage_cycle` |
| More than 32 levels, or 1024 different items | `lineage_too_deep`, `lineage_too_large` |
| A key is not the digest of its candidate, or a decision differs from it | `lineage_mismatch` |

Nothing is written in any of these cases, and the refusal names nobody.

**Every read asks again** whether the review of each summary above the item stands. So a restored database, a
replayed ledger, a cached copy and a worker all get the same answer: `reviewer_not_independent` if a shared
controller or a conflict came to light, or the active appointment was revoked or narrowed. All required domains
must be covered at the same time. The register checks the moment of admission and the current time. An
appointment renewed with a later start can qualify at the current time.

**Previously admitted summaries** are subject to the same ancestry and domain checks. The store retains records
that fail those checks and denies reads. `unsupported(now)` lists summaries whose own review fails, and `admit`
with a qualified outsider's review can make one readable again as a new decision revision.

## Withdrawal

```mermaid
flowchart LR
  W[Signed withdrawal] --> T[Tombstone: every read denied]
  T --> E[Epoch raised: old decisions void]
  E --> P[Purge: delete copies, look again, write receipt]
```

- The target can be a source, an item, a claim, a review or a person, or anything the accepted claim
  rests on: a run, the code it ran, its author, or a review of the claim. Withdrawing a rights grant counts
  too. There is no undo.
- Tombstones live in the governance store, content in this store, digests and lineage in the ledger.
  Restoring old content or an old ledger therefore revives nothing that was withdrawn.
- One withdrawn source is enough, however many others remain.
- A purge can stop anywhere and be repeated. Its receipt says `complete` only if every holder was
  reached and a second look found nothing. A disconnected worker leaves it open.
- A worker asks before every read, so without a connection it serves nothing. On return it forgets
  first.
- `restore` replays withdrawals on the copy before opening it.

## When the code moves on

`observe(repository, commit, blob_at, now)` records which blob each file named by a lesson has at the
head of the followed branch. Admission and every read compare it with the change. Copies and summaries
inherit the answer.

| The file now | Refused with |
|---|---|
| Has the repaired blob | Not refused |
| Has the blob from before the repair: a rejected or reverted pull request | `change_not_in_place` |
| Has another blob, or is gone | `file_changed` |
| Was last looked at a day or more ago | `repository_state_stale` |
| Was never looked at | `repository_not_observed` |

The item is kept, because the branch may return to that code. The comparison uses blobs and not
commits, so a squash merge counts. It is coarse: any edit to the file blocks the lesson until it is
proposed again. The caller vouches that the commit is the branch head.

## Lessons that contradict or replace each other

| Case | What to do | Effect |
|---|---|---|
| Two admitted lessons cannot both be right | `dispute(one, other, now)` | Both, and everything above them, are refused with `lesson_disputed`. Nothing is deleted |
| One of them was wrong | Withdraw that one | The other is readable again |
| The dispute was a mistake | Withdraw the digest of its record | Both are readable again |
| A decision was replaced by a newer one | Admit the new lesson, withdraw the old one as `superseded` | The old one and its summaries are gone |

A dispute only takes away, so it needs no signature, and only a policy owner can end it. It is kept with the
withdrawals, so restoring an old product ledger does not end it. **Nothing finds contradictions by itself.**

**Writing a summary again.** `survivors(key, now)` lists the original lessons of a fallen summary that can still
be read. A summary from them is a new candidate with its own review.

**The same words cannot come back without their origin.** A text is refused with `withdrawn` if an earlier item
with exactly that text rested on a source, or on an item, that was withdrawn and is no longer named. Only
an item retired because its claim was decided again may return, under the new claim. A reworded copy gets through,
so the reviewer must look for one.

## What brings an item down for good

| Event | Read | Purge |
|---|---|---|
| A source, storage permission, person, review, claim, run or **test receipt** is withdrawn | Refused | Deleted |
| Retrieval permission is withdrawn while storage permission stands | Refused | Retained under the storage permission |
| The claim is decided again, for example after contradicting evidence | Refused | Deleted, with a tombstone |
| The claim expires | Refused | Kept |

The tombstone matters after a rollback: an older copy of the ledger still shows the replaced claim as
current, and the governance store does not.

## Recovery drill, synthetic

`python3 tools/run_tests.py test_memory` runs these on real files:

| Step | Observed |
|---|---|
| Item from two sources, with a summary, an embedding and a cached answer | All four readable |
| Withdraw one source | All four denied before any purge. An item from the other source stays |
| Purge, then search all database files for a marker word | 0 copies |
| Crash at four points of the purge, then restart | Denied throughout. The next purge completes |
| Worker offline during the purge | Serves nothing. Receipt says `NO_DECISION` until it returns |
| Restore from a backup made before the withdrawal | Withdrawn items removed before opening |
| Crash while a backup is written | The last whole backup stays in place |
| Restore from an empty, cut or foreign file | Refused with `backup_damaged`. Live memory is untouched |
| Backup holds an item that the ledger does not know | Removed before opening |
| Ledger and content rolled back to before a claim was replaced, after a purge | Still denied, and deleted again |
| Old database copied in by hand | Denied. The next purge removes the items |

`test_memory_lifecycle` also ends a real process with `SIGKILL` at eight moments: while a candidate, its text, an
admission or a copy is written, after the gate, after a tombstone, during a purge and during a restore.
Each is afterwards either whole or absent, or completed by repeating the step. Power loss is not tested.

**The author ran this drill. The independently witnessed drill that #18 asks for has not happened.**

## Cost

`PYTHONPATH=src:.:tests python3 tests/memory_measure.py 10 100 1000 10000`, seconds, one run on a shared 4-core
container with Python 3.13. Half of the lessons lose their source. Compare the growth, not the numbers.

| Lessons | 10 | 100 | 1 000 | 10 000 |
|---|---|---|---|---|
| Lessons in the wide summary | 6 | 51 | 255 | 255 |
| Record the state of a repository (`observe`) | 0.038 | 0.24 | 2.28 | 22.80 |
| Admit one lesson | 0.15 | 0.15 | 0.16 | 0.16 |
| Read one lesson | 0.073 | 0.073 | 0.074 | 0.075 |
| Admit a wide summary | 0.21 | 0.62 | 2.62 | 2.52 |
| Read it | 0.11 | 0.31 | 1.39 | 1.26 |
| Purge, nothing withdrawn | 0.13 | 0.56 | 4.91 | 48.53 |
| Withdraw a source that half rest on | 0.006 | 0.006 | 0.007 | 0.007 |
| Is the summary gone? | 0.034 | 0.24 | 1.19 | 1.18 |
| Purge that half | 0.11 | 0.53 | 4.82 | 48.40 |

**Withdrawing takes the same few milliseconds however many lessons there are**, and admitting or reading one lesson does not slow down either.
A purge and `observe` look at every lesson, so they grow in proportion. Reading a summary checks every lesson above
it, so a wide one is slow to read.

## Limits

- A rollback of the ledger from before the purge that wrote the tombstone is not noticed. Purge soon
  after a claim is decided again.
- Who wrote a lesson counts, not who made its evidence. The authors of runs and claims behind it were kept
  apart from the claim's reviewers by the claim graph (#16).
- For a single lesson, a conflict recorded after admission changes nothing. Withdraw its review.
- Old backups still contain the text until they are deleted. `restore` protects the live store only.
- `secure_delete` overwrites database pages. It cannot reach file-system snapshots or worn flash blocks.
- Copies nobody registered cannot be found. That includes anything a person or model already read.
- Rolling back the governance store too would revive items. That needs the outside anchor named in the
  threat model (#5).
- Restoring an old product ledger forgets that a claim was *superseded*. Withdraw a claim that turned out
  wrong; do not rely on a newer decision alone.
- A model trained on an item is not covered: `training` is a separate right and unlearning is not
  attempted.

### Durable withdrawal and recovery

An authenticated policy-owner withdrawal writes the tombstone, event reference and
new governance epoch in one transaction. Duplicate delivery of the exact signed
record returns its original epoch. New records from old epochs are rejected. The
product ledger synchronizes after commit. If interrupted there, source reads
already fail and replay synchronizes the ledger with the committed event.

A source tombstone covers all operations, including descendants of a withdrawn
container. Withdrawing a retrieval grant denies reads without removing bytes
that still have storage permission. Embedding, RAG, training, fine-tuning and
redistribution grants do not determine memory retention. Old backups are
swept against current governance before replacement. Reconnected workers must
reach current governance, and every served copy must match its lineage digest.
A purge receipt reports observable copies and unavailable holders separately.

Recreating a cached copy rechecks its deterministic key and the original
derivation record. A tombstone on either prevents a new write after purge.
A cache record is usable through its admitted parents and live retrieval rights.
It cannot serve as an independently admitted parent for a new engineering lesson.
