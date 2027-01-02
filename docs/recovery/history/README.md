# Historical reconciliation

**Status: `NO_DECISION`.** The original research package could not be read in this work, because no
session had access to the private Drive folder. Nothing below confirms an earlier count.

This page is the redacted summary. File names, locations, checksums, row content and the provisional
namespace stay in the private manifest.

## What is known

| Item | Reported by the earlier audit | Checked now |
|---|---|---|
| Provisional staging rows | 258, in nine tables | not read |
| Listed file hashes to compare | 18 | not read |
| Original archive checksum | reported as verified | not recomputed |

The nine reported table sizes do add up to 258. That is arithmetic on a report, not evidence about
the files.

## Historical labels

| Label | State | Why |
|---|---|---|
| C9 | unresolved | Original not matched. The label also appears in FZKML OS ADR 0007 at `44a322f956139b5df3884e0f11c539305d2ccea2` as an unrelated capability decision |
| C10 | unresolved | Same, including the unrelated use in ADR 0007 |
| O8 | unresolved | Original not matched |
| S1 | unresolved | Original not matched |

A search of both product repositories at their pinned commits found no trace of the historical
package. That is missing evidence, not proof that no earlier research exists.

## Open questions

1. Which original revision does each of the four labels name?
2. Which record holds the Gemini 01 correction?
3. Which namespace do the Perplexity 01 records belong to?
4. Do the 18 listed hashes and nine table pairs still match the stored files?

## Rules

`src/recovery/` applies these, with tests:

- A row is `(namespace, table, key)`. A short label is never an identity by itself, and no
  identifier is reused from another project.
- Replaying a package, or repacking it in another order, adds zero logical rows.
- A changed byte under a known key is a conflict. The first value stays and a person decides.
- An alias that points into another project is a conflict, not a merge.
- Evaluator-only tables and connection tests are excluded by name before any row is read.
- An unreadable source is `missing_evidence`. It is never counted as zero.
- "Agent 02", "Agent 03", "Gemini" and "Perplexity" stay four submitters. Similar spelling, equal content or
  someone's claim that two are one becomes a question for a person. Nothing merges them.
- A wave is quoted from the original. If no original states it, it is `not_stated`.
- No new wave or canonical identifier is assigned. The schema has no way to say so.

## What each row rests on

`History.absorb(batch, package=<digest of the exact bytes>)` keeps, for each row, every batch that says exactly the same.

| Standing | Meaning |
|---|---|
| `supported` | At least one source that still stands agrees |
| `contested` | The same, but another standing source says something else |
| `unsupported` | Every source was withdrawn. The row stays, and must not be used |
| `not_recorded` | From a history of version 1.0.0. Read the package again to fill it in |

`withdraw(history, digest, reason)` takes back a batch or a whole package and names the rows that lose support.

- The other value of a contested row never moves in by itself. A person decides.
- A withdrawn batch is refused everywhere. A withdrawn package is refused too, also for new batches cut from it.
- A batch that came in two packages still stands after one is withdrawn.
- Nothing downstream is told. Whoever used the rows gets the list: the register (#4) and the evidence graph (#16).

`source_report(history, expected, listed, seen)` counts what is missing. **A package that nobody looked at is
`not_checked`, never present.** The record `recovery.sources` has no field for a name, key, digest or place.

## To finish this

The order for all three modules, and what must be true before a first real import, is in [ingestion.md](ingestion.md).

1. Give one session read access to the original package, or run the same steps where it is readable.
2. Compute the archive checksum. Compare the listed files:
   `compare_files(read_sidecar(text), names, read, expected=18)`.
3. Build a batch from the original tables and one from the staged tables with
   `read_batch(namespace, tables, expected=<reported table sizes>)`, and pair them:
   `compare_tables(original, staged, expected=9)`. Only `verified` counts.
4. Match the four labels with `resolve_label`, using immutable revisions.
5. List every submission with `reconcile_agents` and answer its questions by hand.
6. Absorb each batch with the digest of its package. Keep the progress as a private `recovery.history` record. After an interruption, `History.load` goes on from it,
   and absorbing the same package again adds nothing.
7. Publish only a `recovery.reconciliation` and a `recovery.sources` record, and have someone other than its author accept it.

The results of steps 2, 3 and 5 name files and rows. They are private.

### Inventory expected submissions and corrections

Pass `expected` revisions from a custodian's checklist to `reconcile_agents`.
The private revision inventory now distinguishes observed, missing, contested,
explicitly superseded, and unresolved revisions. A `Supersession` names two
exact revision/digest pairs for the same submitter and project. A missing
original, competing successor, conflicting digest, or cycle stays unresolved.
File ordering and equal content do not resolve a historical claim.

The synthetic acceptance scenario compares 18 invented checksums and nine
pairs totaling 258 invented rows, then replays the batch without adding a row.
The real C9, C10, O8 and S1 origins, Gemini correction and Perplexity namespace
are still unresolved. The original, checksum sidecar, staging tables, and an
independent coordinator decision remain required.

Replay validates batch routes, the batch digest and the row and package digest
formats before recording any history. Retain the exact source bytes for verification.

Use `source_report(history, expected, listed, seen, namespace=...)` from the
private reconciliation when the expected row roster belongs to one project.
Table counts and row standing stay within that exact namespace, even if another
project uses the same table names. The package counts still describe the full
archive inventory supplied to the audit. The report emits counts and gap codes
only. A report for an unobserved project leaves its expected rows unresolved.
