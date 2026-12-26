# Optional remote evidence (#42)

**Recommendation: no-go for now.** Nothing shows that local storage is insufficient, and cost is not the
obstacle: key custody and deletion are. Decision: `NO_DECISION` until an owner signs.

Nothing here is deployed, provisioned or connected. The code is a simulation in memory, and its
"encryption" is a labelled stand-in that must never protect real data.

## First choice: local only

| | Local immutable storage plus an offline copy | Private remote storage |
|---|---|---|
| Losing the machine | Recover from the offline copy | Recover from remote, if key and anchor survived |
| Losing the building | Lost, unless a copy is elsewhere | Recover |
| New parties to trust | None | Provider, its staff, its backups |
| Deletion | Delete the copies you hold | Ask the provider, and destroy the key |
| New failure modes | Few | Duplicates, partial index, stale restore, lost keys |
| Work to run | Rotate a disk | Keys, credentials, monitoring, drills |

**Reconsider when one of these is measured:** evidence outgrows local storage; recovery from the offline copy
misses the objectives below; or a second site must read evidence.

## Design, if it is ever approved

```text
trusted host                               provider
ledger -> seal with object key -> queue -> ingest -> bucket (create once)
governance store: tombstones, newest       \-----> index (unique name)
checkpoint, revocations
```

| Party | May | May not |
|---|---|---|
| Writer | Send sealed bytes to the ingest boundary | Read, list, delete |
| Ingest | Check signature and size, create once, add an index row | Decrypt, overwrite, delete |
| Reader (recovery only) | Read sealed bytes | Write, delete, decide what is current |
| Retention | Delete by name after a tombstone | Read, decrypt |
| Policy (local) | Decide what is forgotten and which checkpoint is newest | Delegate that to the provider |

Rules, each tested in the simulation:

1. **Local first.** Without a cloud everything local works. The remote side never decides anything.
2. **Create once.** Name and sealed bytes are the same on every retry. Other bytes under that name are a
   conflict and go to the dead letters.
3. **Object, then index.** A missing row is repaired by the next delivery or by a restore.
4. **Names reveal nothing.** A name is a keyed hash. A plain digest would let the provider test guesses.
   The provider still sees sizes, times and counts.
5. **Forgetting:** tombstone, then key, then object. A crash in between leaves something unreadable or refused.
   A revoked record counts as forgotten. So does everything made from something revoked or withdrawn, at any
   distance, following the inputs of each record. The end of a retention period takes nothing else along,
   but a later withdrawal of the same record does.
   `due` lists what still has to be deleted.
6. **Only the newest checkpoint** is restored, with all its parts. On a new machine, its digest must come from
   a copy kept elsewhere, the anchor. Once restored, it does not go back to an older checkpoint. The new machine takes over what was forgotten before it fetches anything,
   with the lineage of every object. So a withdrawal still reaches a record when one between them is missing. The
   lineage uses keyed names, but shows which objects belong together. An input that no machine ever held is
   known only by its id and digest, not by what it was made from.
7. **Restored is not authorized.** Records come back outside the live ledger, with a report. A new machine moves
   policy past the epoch of the checkpoint, so all restored permissions are void. Revoked people, agents and keys
   are **not** in a checkpoint: enroll again only who should have access. The order of work in [incident recovery](../../security/incident-recovery.md) applies.
8. **Class.** Only `public` and `internal`. Never prompts, raw logs, evaluator answers or credentials.

## Drill results

Synthetic, run by the author, in `tests/test_remote_evidence.py`. Not run by an independent person.

| Drill | Result |
|---|---|
| Duplicate delivery | One object, one row |
| Corrupt, swapped or missing object | Named in the report. The others return. `PARTIAL` |
| Partial index | Rebuilt from the checkpoint |
| 4,500 records, more than one part holds | All returned |
| Missing key | Nothing returns. `key_missing` |
| Revoked or forgotten record, also when the provider brings it back | Refused |
| Stale or edited checkpoint | `REFUSED`, nothing returns |
| New machine without an anchor | `REFUSED` |
| New machine, then a second checkpoint and an old ledger copy | Forgotten and revoked records stay refused |
| Object locked by a retention rule | Refused and unreadable at once, deleted when the lock ends |
| Empty, cut, extended or zeroed object | `object_corrupt`. The others return |
| Restored twice | Same records. No second tombstone and no further epoch |
| Older checkpoint with its own anchor, after a newer one was restored | `REFUSED` |
| Governance store from an old backup | `REFUSED`. Start with an empty store instead |
| One of several keys missing | One record lost and named |
| Restart after a key was destroyed | The key stays destroyed |
| Revoked source | Everything made from it is refused, and due for deletion |
| Withdrawal after the retention of that record ended | Everything made from it is refused |
| New machine makes something from a withdrawn record | Refused, also after a second restore |
| Revoked source, and a record in between is missing or expired | Everything after it is refused |
| Cloud disabled | Local work goes on |

## Recovery objectives

Proposed. Not measured.

| Objective | Target | Depends on |
|---|---|---|
| Lost work (RPO) | At most 24 hours | A checkpoint a day, and its digest copied elsewhere |
| Time to recover (RTO) | At most 8 working hours | Key and anchor at hand |
| Drill | Every quarter, on a clean machine, by someone else | An owner |
| After any forgetting | A new checkpoint and anchor the same day | Otherwise a total loss forgets what was forgotten |

## Keys

The real build needs an approved library with authenticated encryption, a random key for each object, those
keys wrapped by a master key that is never on the provider, and two offline copies of the master key with two
holders. Losing it loses everything. The simulation derives object keys from one secret, so whoever holds the
secret can derive a "destroyed" key again. **Random object keys are therefore required for real deletion.**

## Cost

Cloudflare as the example, because the issue names it. Published prices, read on 2026-12-24. The volumes are
invented.

| Part | Price | 2 GB, 10,000 records a month | 500 GB, 1 million records a month |
|---|---|---|---|
| Workers Paid plan | $5.00 a month | $5.00 | $5.00 |
| R2 storage | 10 GB free, then $0.0185 per GB-month from 2027 | $0.00 | $9.07 |
| R2 writes | 1 million free, then $4.50 per million | $0.00 | $0.00 |
| D1 rows | 50 million written free, then $1.00 per million | $0.00 | $0.00 |
| Queue | 1 million operations free, then $0.40 per million. Three per message | $0.00 | $0.80 |
| **Total** | | **$5.00** | **$14.87** |

Storage until 2027-01-01 costs $0.015 for a new subscription. Retries, reads, taxes and the free plan are left
out. Operator time is unknown and is likely the largest cost: two hours a month outweighs the whole table.

What the provider's documentation says, and what it means here:

- R2 evaluates `If-None-Match: *` atomically, so create-once holds. But after a delete, a delayed write can
  create the name again. So the tombstone is checked on every read, not only at deletion.
- Queues deliver at least once, and drop a message after its last retry unless a dead-letter queue is set. A
  dead letter without a consumer is deleted after 4 days, so the local side must keep its own list.
- A D1 restore overwrites the database in place, up to 30 days back. That could revive a deleted row, so
  tombstones live only on the local side.
- A bucket lock blocks deletion, also by lifecycle rules. Keep a lock shorter than any deletion promise.

## Retention and deletion test plan

Evidence: 1 year, then `expired`. Revoked or withdrawn: at once. Tombstones: as long as the project. The policy
owner decides these.

Before go-live, on synthetic data in a separate account:

1. Store 100 records. Forget 10. Check that reads fail at once and the objects are gone.
2. Restore the provider's index and bucket to a moment before that. Check that the 10 stay refused.
3. Delay one write until after its deletion. Check that it stays refused.
4. Lock 5 objects, forget them, and check that they are unreadable now and gone when the lock ends.
5. Rebuild on a clean machine from anchor and key. Check that the 10 are still refused.
6. Ask the provider in writing how long its own backups keep deleted objects. Record the answer.

## Rollback

Turn the route off. Local work continues without a change. Then export nothing, destroy the object keys, delete
the bucket, index and queue, revoke the credentials, and keep the tombstones.

## Sign-off required

| Role | Signs for | State |
|---|---|---|
| Policy owner | Go or no-go, retention, data class | NOT_OBTAINED |
| Security owner | Keys, credentials, provider terms | NOT_OBTAINED |
| Operator | Objectives and quarterly drill | NOT_OBTAINED |
| Independent reviewer | Design and deletion test results | NOT_OBTAINED |

## What would invalidate this

A price or guarantee that changes, measured evidence volume, a different provider, or another key library.

## Sources

[R2 pricing](https://developers.cloudflare.com/r2/pricing/),
[R2 conditional operations](https://developers.cloudflare.com/r2/api/s3/conditional-operations/),
[R2 bucket locks](https://developers.cloudflare.com/r2/buckets/bucket-locks/),
[Workers and D1 pricing](https://developers.cloudflare.com/workers/platform/pricing/),
[D1 Time Travel](https://developers.cloudflare.com/d1/reference/time-travel/),
[Queues pricing](https://developers.cloudflare.com/queues/platform/pricing/),
[dead-letter queues](https://developers.cloudflare.com/queues/configuration/dead-letter-queues/)
