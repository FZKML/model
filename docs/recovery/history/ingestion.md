# Before a first real import (#3, #4, #7)

**Not allowed yet, and not done.** No session has read a private file. This is the order to follow once the owner allows it,
and it has been tried on invented data only.

## What must be true first

| Condition | Who | Decision |
|---|---|---|
| Someone may read exactly one folder, until a stated date | Owner | [6](../../programme/decisions.md#6-research-register-and-private-originals) |
| That account cannot open evaluator folders | Owner | 6 |
| The private records have a place outside GitHub | Owner | 6 |
| A reviewer who did not write these tools is appointed | Owner | [5](../../programme/decisions.md#5-independent-reviewers) |

If one of them is missing, stop. A session that finds itself able to read more than it was given stops too, and says so.

## Order

| Step | Input | Function | Goes on only if |
|---|---|---|---|
| 1. List the folder, read-only | Folder ids | `archive.walk`, then `Inventory.advance` | The catalogue has no gap, or each gap is explained |
| 2. Hash the package before opening it | Exact bytes | `fzkml_common.sha256` | It equals the reported checksum |
| 3. Compare the 18 listed files | Checksum list | `compare_files` | `verified` |
| 4. Read the nine original and nine staged tables | Opened files | `read_batch(…, expected=…)`, `compare_tables(…, expected=9)` | `verified`, 258 rows |
| 5. Absorb the batches, original first | Batches, package digest | `History.absorb(…, package=…)` | No conflict, or each is with a person |
| 6. Save after every batch | History | `History.save`, sealed | The record loads again |
| 7. Count what is missing | History, expected tables, listed packages, what step 1 saw | `source_report` | `complete` |
| 8. Compare with the register, writing nothing | Profile, signed confirmation | `register.plan` | `ready` |

Steps 1 to 7 give no permission for step 8. **Writing to the register needs its own authorization**, and no code here can do it.

## If something goes wrong

| What happens | What to do | What must not happen |
|---|---|---|
| Interrupted | Load the last saved history and absorb everything again | Guessing where it stopped |
| Checksum differs | Stop. Keep both digests | Taking the newer file |
| Same key, other content | The first value stays, a person decides | A winner by order or date |
| A source is withdrawn | `withdraw`, then pass the list to #4 and #16 | Deleting the rows |
| A file cannot be read | It is `unreadable`, a gap | Counting it as empty |
| A file with an evaluator name | It stays closed and is only counted | Opening it to be sure |

## What may be published

`recovery.reconciliation`, `recovery.sources`, `archive.summary` and `register.report`. They hold counts and codes.
Everything else holds names, keys or digests of private files, and stays private.
