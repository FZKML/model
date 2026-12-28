# Shared record contract, version 1.0.0

Schemas: [`envelope`](../../schemas/common/envelope-1.0.0.json),
[`record`](../../schemas/common/record-1.0.0.json),
[`defs`](../../schemas/common/defs-1.0.0.json). Python: `fzkml_common`.

A record is `{"envelope": …, "payload": …}`. **A valid record proves integrity. It does not prove who
wrote it, and it never grants permission.**

## Envelope fields

| Field | Meaning |
|---|---|
| `schema_version` | Envelope version, `1.0.0` |
| `kind` | `<module>.<name>`, which selects the payload schema |
| `subject` | `id` of the thing described, and `digest` of the canonical payload |
| `revision` | 1, 2, 3 … per `(kind, subject.id)`. From 2 on, exactly one input has role `supersedes` |
| `digest` | Digest of the envelope without this field |
| `purpose` | One declared purpose, from the closed list in `defs` |
| `actor` | Claimed `id` and `role`. An assertion only |
| `policy_epoch` | Policy in force. Advancing the epoch makes earlier decisions stale |
| `created_at` | `YYYY-MM-DDTHH:MM:SSZ`, a real UTC time. No offset, fraction or leap second |
| `inputs` | What the record depends on: `role`, `id`, `revision`, `digest`. Sorted, no duplicates |
| `decision` | `outcome`, `reasons`, and `invalidated_by`: what would void the record |

Upstream identifiers such as a commit go in `inputs[].revision` or the payload, not in `revision`.

## Canonical bytes

RFC 8785 with a smaller data model:

- UTF-8 without a byte order mark, no insignificant whitespace.
- Object keys sorted by UTF-16 code units. Duplicate keys are refused, after unescaping.
- Integers only, within ±(2^53 − 1). Floats, exponents, `-0` and `NaN` are refused.
- Strings are kept as they are, with no Unicode normalization. Lone surrogates are refused.
- At most 1 MiB and 32 levels.

## Digests

```text
payload  = sha256("fzkml.payload.v1\n"  || canonical(payload))
envelope = sha256("fzkml.envelope.v1\n" || canonical(envelope without "digest"))
artifact = sha256(raw bytes)
```

All are written `sha256:<64 lowercase hex>`. The prefixes stop one kind of digest being passed off as
another.

## Versions

| Written by | Read by 1.0.0 reader | Read by a reader for 1.0.0 and 1.1.0 |
|---|---|---|
| 1.0.0 | accepted | accepted |
| 1.1.0 | `unsupported_version` | accepted |
| 2.0.0 | `unsupported_major` | `unsupported_major` |

Readers accept only versions they list, because a newer minor version may add a field that an older
reader would have to ignore. Deploy readers before writers. To roll back, stop the new writer, then
restore the old reader: old records stay readable and newer ones are refused, not misread.

- **Major**: a field removed or reinterpreted, or a change to canonical bytes or digests.
- **Minor**: an optional field or a new enum value.
- **Patch**: wording only.

A published schema file never changes. Add a new file.

## Failure codes

| Code | Cause |
|---|---|
| `not_utf8`, `malformed_json`, `too_large`, `too_deep` | Unreadable or over the limit |
| `duplicate_key`, `unsupported_number`, `unsupported_type`, `lone_surrogate` | Outside the data model |
| `unknown_field`, `schema_violation`, `malformed_timestamp` | Schema mismatch |
| `unsupported_major`, `unsupported_version`, `unknown_kind` | No reader for it |
| `digest_mismatch`, `unsorted_set`, `broken_lineage` | Internally inconsistent |
| `storage_unavailable`, `inside_transaction` | Nothing was stored: storage failed, or a lasting write was tried inside another transaction |
| `stale_revision`, `revision_gap`, `stale_policy_epoch`, `future_policy_epoch`, `unknown_record` | Ledger state |

Codes are part of the interface. Messages are not, and they never contain rejected content.

## Use it

```python
from fzkml_common import Ledger, reference, seal

record = seal(
    kind="common.note", subject_id="synthetic:note:1",
    payload={"schema_version": "1.0.0", "synthetic": True, "text": "hello"},
    purpose="synthetic_test", actor={"id": "test:producer", "role": "producer"},
    policy_epoch=0, created_at="2030-01-02T03:04:05Z",
)
ledger = Ledger("ledger.sqlite")
ledger.append(record)              # idempotent; refuses stale, forked or out-of-epoch records
ledger.require_current(record)     # call at the moment of use, not only at write time
```

`Ledger.find(kind, field, value)` returns matching records in append order, each one verified again. For `identity`,
`coordinate` and `locator.repository_id` it uses an index; any other field reads every record of the kind. The indexes
hold no decision and no second copy of a record. SQLite updates them in the same transaction as the append. Opening an
older file adds them once, all or none: 0.3 s for 28,000 records, 3 s for 283,000. Older code can still use the file.

## Known limits

- No authentication. #5 adds authenticated statements on top.
- `require_current` checks one record. Following invalidation through derived records is the job of
  the modules that hold them.
- Someone who can write the SQLite file can replace it whole. Digests expose edits to a record, not
  a missing or rolled-back file.
