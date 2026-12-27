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

Conditions 1 to 6 are checked before the capability is spent and again in the transaction that admits. A
change in between costs the capability and admits nothing.

Raw logs, credentials, held-out tasks and long texts are refused. The held-out list holds digests, so
only exact copies of a text, paragraph or line are caught.

## Who may review a summary (#143)

`lineage.trace` visits everything above an item once, in the ledger, and collects every author.

| Situation | Refused with |
|---|---|
| The reviewer shares a controller with any author, now or at any time | `reviewer_not_independent` |
| A conflict with any author is recorded, or the appointment is missing, over, revoked or for another domain | `reviewer_not_qualified` |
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
controller or a conflict came to light, or the appointment was revoked. An appointment that simply ended does
not matter, because the register is asked about the moment of admission. An appointment renewed with a later
start has to be current instead, so keep the start when renewing.

**Summaries from before this rule** were reviewed against their own author only. Those that fail it cannot be
read. They are kept, not deleted. `unsupported(now)` lists them, and `admit` with a review by an outsider makes
one readable again, as a second revision of its decision. Withdraw those nobody will review.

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

## What brings an item down for good

| Event | Read | Purge |
|---|---|---|
| A source, permission, person, review, claim, run or **test receipt** is withdrawn | Refused | Deleted |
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

**The author ran this drill. The independently witnessed drill that #18 asks for has not happened.**

## Limits

- A rollback of the ledger from before the purge that wrote the tombstone is not noticed. Purge soon
  after a claim is decided again.
- Who wrote a lesson counts, not who made its evidence. The authors of runs and claims behind it were kept
  apart from the claim's reviewers by the claim graph (#16).
- The reviewer has to qualify for the domain of the summary. The domains of its lessons are not compared.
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
