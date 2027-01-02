# Register reconciliation

**Status: `BLOCKED`.** The authoritative register has not been identified. Its identity, version and
28 tabs need confirmation from its owner. No register was created and nothing was written to Drive.

What exists is a dry-run engine, tested on synthetic data. It cannot write to a provider.

## Input the owner must supply

A private `register.profile` record with:

- the register id and the digest of the owner's confirmation, described below;
- exactly 28 tab names;
- nine tables, each routed to one tab, with its key column;
- the 19 resource columns, the 10 evidence columns and the evidence column that names its source;
- known legacy aliases.

The real names are not in this repository. The fixtures use `resource_field_01` and similar, so
nobody mistakes them for the real layout.

## The owner's confirmation

The flag in the profile is only a claim. `confirm(authority, statement, profile, now)` checks a signed
`register.confirmation` and returns what `plan` needs as `owner`. It must:

- be signed by a `register_owner` in the governance plane, with a key that is still valid;
- name this register id, the version the owner looked at, and the exact layout (`layout_digest`);
- say `PASS`, belong to the current policy epoch and last at most 30 days.

Any change to the tabs, columns, routes, aliases or namespace voids it. Ask again before each write of a real
import, so that withdrawing it stops the next one.

No owner has signed anything yet. The role is not assigned to anyone.

## Reading the register

`read_register(id, profile, pages)` builds the snapshot. It refuses a missing or overlapping page
(`incomplete_snapshot`), pages from two versions (`snapshot_changed`), and a key that names two rows
(`key_repeated_in_register`). A page received twice is harmless.

`compare_layout` names each missing, unexpected, renamed or reordered tab and column.
`reconcile_keys` shows how resource and evidence keys fit together: evidence without a resource, one evidence
key with several resources, resources without evidence, and legacy keys still in use. Both are private.

## Outcome of each row

| Outcome | When |
|---|---|
| `new` | Key is not in the register and was never imported |
| `updated` | The register still holds exactly what we last imported, and the batch now differs |
| `duplicate` | Same content is already there, or repeated in the batch |
| `rejected` | Unknown table, wrong columns, wrong type or bad key |
| `conflicting` | A person edited or removed the row, another project owns the key, one key has two contents, or the row is still there under its legacy key |
| `pending` | Its tab is missing, or evidence names a source that is not usable yet |

Every staged row gets exactly one outcome, also when the plan is blocked. Evaluator-only tables are
excluded by name and only counted.

## What blocks an import

`register_not_confirmed`, `register_not_found`, `register_version_behind`, `several_candidate_registers`,
`incomplete_snapshot`, `missing_tab`, `unexpected_tab`, `column_mismatch`,
`unknown_table`, `partial_batch`, `conflicts_present`.

## Import procedure, rehearsed in memory

1. Plan against one register version. Have the plan reviewed.
2. Before each write, compare the register version and the row with the plan. Any difference stops
   the run.
3. Record the intent, write one row, read the exact row back and compare digests.
4. After an interruption, continue from the journal. A recorded write that never happened is redone.
5. To undo, walk the journal backwards. It stops if someone has edited a written row since.

Planning the same batch again then gives only duplicates, even if the import ledger is lost.

## When a source is withdrawn

`retraction(profile, rows, candidates, imported, owner)` is a dry run too. It takes the rows that lost all support in the
history (#3) and says what would leave the register. Pass the `History` instance to
keep namespace information through the handoff. The planner selects unsupported
rows in the confirmed layout's namespace. Rows with another live source and rows
from other projects are excluded. The register must pass the same checks as for an import.

| Outcome | When |
|---|---|
| `retract` | The register holds exactly what we last imported |
| `gone` | It was never imported, or somebody removed it already |
| `conflicting` | A person edited it, no import wrote it, another project owns it, or it is there under its old key. **It stays** |
| `pending` | Evidence whose resource would go, although its own source still stands. A person decides |
| `rejected` | Unknown table |

A retracted row stays in the import ledger. If a batch brings it again, `plan` answers `removed_from_register`, so it does
not come back by itself. `register.retraction` is private, and `register.retraction_report` has counts only.
**Taking a row out needs the same separate authorization as writing one.**

## Limits

- A provider must offer a version that changes with every edit. Without one, an edit to another row
  during the import goes unnoticed until the next plan.
- The provider side of compare-and-write is not atomic in a spreadsheet. A real import should hold an
  agreed edit freeze.
- `register.plan` is private. Publish only `register.report`, which has counts.

### Restore an interrupted rehearsal

For a synthetic profile, `Rehearsal.checkpoint(...)` seals the exact profile, import plan, and intent
prefix. It keeps the old values and owner metadata needed for rollback, so the
checkpoint is private. For a synthetic replay on Linux, pass a `before_write` callback that calls
`save_checkpoint(path, ...)` for negative indices. Negative indices mark
recorded intents immediately before their writes. The method uses a private
temporary file in the existing checkpoint directory and atomically replaces
the checkpoint. Read it with `fzkml_common.load(path.read_bytes())` on restart.
Keep the checkpoint and synthetic register snapshot in approved private storage. `Rehearsal.resume(...)`
revalidates the policy epoch, staged batch, plan, layout, intent digests and
register version. It retries only the final intent if the exact write had not
arrived. A change after intent recording stops before the write. Rollback
restores old values and ownership, including the absence of an owner annotation.
`progress()` exposes counts without keys or values.

### Future Drive reader

The read-only `RegisterReader` boundary requests one owner-confirmed register,
version and exact tab set. The caller supplies a separate live authorization
check. `read_confirmed_register` rechecks confirmation and authorization at each
page boundary, refuses another register or version, and returns only a complete
snapshot. A future adapter must bind the remote request to those same revisions
and authorized ranges, suppress evaluator-only content, and keep opaque IDs,
credentials and the checkpoint out of this repository. The interface contains no
provider write operation. The real identity and owner's confirmation remain
`BLOCKED`; every run here uses an invented register.

The confirmed reader accepts a `ReadLimits` ceiling for pages, rows, cells
and UTF-8 bytes. Every received page counts, including repeats. A page outside
the confirmed version or tab set, an impossible range, or an exhausted
budget aborts the read before planning. The reader rechecks authorization
before releasing the assembled snapshot. The approved provider still owns
transport-level byte limits, request timeouts, revision checks, and read-only
credentials.
