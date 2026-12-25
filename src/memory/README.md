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
5. A review of this exact candidate by someone whose controller is not the author's, and who is
   qualified for the domain and free of a recorded conflict with the author at that time. Pass the
   reviewer register's (#6) `qualified_for`. **Without one nobody qualifies.**
6. A single-use `admit_memory` capability through the gate (edge `e07`).

Conditions 1 to 5 are checked before the capability is spent and again in the transaction that admits. A
change in between costs the capability and admits nothing.

Raw logs, credentials, held-out tasks and long texts are refused. The held-out list holds digests, so
only exact copies of a text, paragraph or line are caught.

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
| Old database copied in by hand | Denied. The next purge removes the items |

**The author ran this drill. The independently witnessed drill that #18 asks for has not happened.**

## Limits

- For a summary, a conflict is looked for with its own author, not with the authors of the lessons it
  summarises. Each of those had its own review.
- Old backups still contain the text until they are deleted. `restore` protects the live store only.
- `secure_delete` overwrites database pages. It cannot reach file-system snapshots or worn flash blocks.
- Copies nobody registered cannot be found. That includes anything a person or model already read.
- Rolling back the governance store too would revive items. That needs the outside anchor named in the
  threat model (#5).
- Restoring an old product ledger forgets that a claim was *superseded*. Withdraw a claim that turned out
  wrong; do not rely on a newer decision alone.
- A model trained on an item is not covered: `training` is a separate right and unlearning is not
  attempted.
