# Acquisition lifecycle (#10)

Takes one exact, already identified artifact from "we know it exists" to "readers may use it". **Real
acquisition is disabled**: the code contains no network client, and it refuses every host outside the
reserved `.invalid` domain.

## States

```mermaid
stateDiagram-v2
  [*] --> DISCOVERED
  DISCOVERED --> SOURCE_REVIEW
  SOURCE_REVIEW --> RIGHTS_REVIEW
  RIGHTS_REVIEW --> SECURITY_REVIEW
  SECURITY_REVIEW --> APPROVED
  APPROVED --> QUARANTINED
  QUARANTINED --> VERIFIED
  VERIFIED --> INDEXED
  INDEXED --> PUBLISHED
```

A named review state means that review is still **waiting**. To leave it:

| From | To | Needs |
|---|---|---|
| `DISCOVERED` | `SOURCE_REVIEW` | A valid plan |
| `SOURCE_REVIEW` | `RIGHTS_REVIEW` | Independent `source_review` |
| `RIGHTS_REVIEW` | `SECURITY_REVIEW` | Live rights decisions for `acquisition` and `storage` |
| `SECURITY_REVIEW` | `APPROVED` | Independent `security_review` |
| `APPROVED` | `QUARANTINED` | The same rights again, a single-use `acquire` capability with its review, and bytes that match the plan |
| `QUARANTINED` | `VERIFIED` | A live `storage` right, and bytes read back from disk that match |
| `VERIFIED` | `INDEXED` | `indexing` right, and the digest of an index built elsewhere |
| `INDEXED` | `PUBLISHED` | `retrieval` right, independent `publish` review, and bytes on disk that still match |

"Independent" means that reviewer and requester have never shared a controller. One who changed employer does not
count.

Ways back or out:

| Result | From | Who |
|---|---|---|
| `REJECTED` | Any state before bytes arrive | Reviewer, rights reviewer or policy owner |
| `REVOKED` | Any state that has not ended | The same |
| One step back (rollback) | `QUARANTINED` or later | The same |
| Back to `APPROVED` (damaged) | `QUARANTINED` or later | `verify` or `reconcile`, when the stored bytes are missing or changed |
| `EXPIRED` | Any unpublished state once the plan has run out | Anyone |

Ending an acquisition, or rolling it back to `APPROVED`, deletes the bytes. Orders work while the system
is stopped. After a rollback, a used review does not count again, including the one for `acquire`.

## How a transfer is bounded

The plan fixes digest, size, largest size, exact hosts, number of redirects and total time. Every
redirect is checked before it is followed. The download is hashed as it arrives and stops at the first
excess byte. Live rights, plan expiry and acquisition state are checked before each transport open, before
writing each chunk, and again before committing custody.

## Interruption

**The records in the governance store are the state. A file on disk means nothing by itself.** Records are written after the bytes
are safely on disk, and before bytes are deleted. After a restart, run `recover()` before any worker: it
deletes every file that no current record vouches for. It only ever works in a directory this module
created for this same store. Restoring an old product ledger does not undo a revocation.

| Interrupted | Afterwards |
|---|---|
| During download | State stays `APPROVED`. The partial file is deleted. A new capability is needed. |
| After the file, before the record | The same |
| After a revocation, before deletion | State is `REVOKED`. The file is deleted. |

Then run `reconcile(now)`. It reads every stored file again. Where one is missing or changed, it deletes what is
left and sets the acquisition back to `APPROVED`, so a new review and capability are needed to fetch it again.

The tests kill a real process with `SIGKILL` during the download, after the file, inside the open transaction and
between a revocation and its deletion. Power loss is not tested.

Repeating a completed step with the same evidence returns the existing record. Two workers cannot both
quarantine one acquisition.

## Limits

- The synchronous mock transport must return from an in-flight call before acquisition can observe
  a withdrawal, revocation or stop. No live client is enabled.
- Checking host names does not defend against DNS changes. A real transport must also refuse private
  addresses. That and process isolation are #12 and #21.
- `now` comes from the caller.
- A published copy already read by someone cannot be recalled.

### Model custody observation

`verify_custody(acquisition, storage_decision, identity=…, artifact_digest=…, now=…)`
checks the exact expected artifact, current acquisition state, plan expiry,
live storage rights and the file on disk. It returns a sealed observation
with exact plan, transition and rights references. It returns no bytes
and grants no permission. Recheck custody at each activation boundary
because revocation, rollback or replacement can invalidate an observation.

Custody and state transitions stream integrity checks in one-MiB chunks.
A symlink, hard link or non-regular file cannot stand in for quarantined
bytes, even if a linked target has the expected digest.

Custody hashing checks that the directory entry still describes the same
regular file with unchanged metadata at the end of the read. A replacement
during verification requires a fresh check. The receipt describes custody at
verification time and conveys no durable permission to use the file.
