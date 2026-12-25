# Register reconciliation

**Status: `BLOCKED`.** The authoritative register has not been identified. Its identity, version and
28 tabs need confirmation from its owner. No register was created and nothing was written to Drive.

What exists is a dry-run engine, tested on synthetic data. It cannot write to a provider.

## Input the owner must supply

A private `register.profile` record with:

- the register id and a digest of the owner's confirmation;
- exactly 28 tab names;
- nine tables, each routed to one tab, with its key column;
- the 19 resource columns, the 10 evidence columns and the evidence column that names its source;
- known legacy aliases.

The real names are not in this repository. The fixtures use `resource_field_01` and similar, so
nobody mistakes them for the real layout.

## Outcome of each row

| Outcome | When |
|---|---|
| `new` | Key is not in the register and was never imported |
| `updated` | The register still holds exactly what we last imported, and the batch now differs |
| `duplicate` | Same content is already there, or repeated in the batch |
| `rejected` | Unknown table, wrong columns, wrong type or bad key |
| `conflicting` | A person edited or removed the row, another project owns the key, or one key has two contents |
| `pending` | Its tab is missing, or evidence names a source that is not usable yet |

Every staged row gets exactly one outcome, also when the plan is blocked. Evaluator-only tables are
excluded by name and only counted.

## What blocks an import

`register_not_confirmed`, `register_not_found`, `several_candidate_registers`, `missing_tab`,
`unknown_table`, `partial_batch`, `conflicts_present`.

## Import procedure, rehearsed in memory

1. Plan against one register version. Have the plan reviewed.
2. Before each write, compare the register version and the row with the plan. Any difference stops
   the run.
3. Record the intent, write one row, read the exact row back and compare digests.
4. After an interruption, continue from the journal. A recorded write that never happened is redone.
5. To undo, walk the journal backwards. It stops if someone has edited a written row since.

Planning the same batch again then gives only duplicates, even if the import ledger is lost.

## Limits

- A provider must offer a version that changes with every edit. Without one, an edit to another row
  during the import goes unnoticed until the next plan.
- The provider side of compare-and-write is not atomic in a spreadsheet. A real import should hold an
  agreed edit freeze.
- `register.plan` is private. Publish only `register.report`, which has counts.
