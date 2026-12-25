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

## To finish this

1. Give one session read access to the original package, or run the same steps where it is readable.
2. Compute the archive checksum. Compare the listed files:
   `compare_files(read_sidecar(text), names, read, expected=18)`.
3. Build a batch from the original tables and one from the staged tables with
   `read_batch(namespace, tables, expected=<reported table sizes>)`, and pair them:
   `compare_tables(original, staged, expected=9)`. Only `verified` counts.
4. Match the four labels with `resolve_label`, using immutable revisions.
5. List every submission with `reconcile_agents` and answer its questions by hand.
6. Keep the progress as a private `recovery.history` record. After an interruption, `History.load` goes on from it,
   and absorbing the same package again adds nothing.
7. Publish only a `recovery.reconciliation` record, and have someone other than its author accept it.

The results of steps 2, 3 and 5 name files and rows. They are private.
