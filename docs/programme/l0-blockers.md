# What blocks L0 Research Intelligence

**L0 is blocked. None of its five requirements is complete.** The code for all of them exists and passes its tests on
invented data. What is missing now is not code: private sources, an owner's decisions and independent reviewers.

State of `main` at `39bb59d` on 2026-12-27. All code named here is merged. The requirements are those of
[`criteria.json`](../../src/readiness/criteria.json). The issues stay open.

| Word | Meaning here |
|---|---|
| Implemented | The code exists |
| Tested | Its author's tests pass, on synthetic data only |
| Independently reviewed | Someone who did not write it accepted it. AI sessions of one person do not count |
| Authorization pending | A named role must decide or sign |
| Source unavailable | No session can read the real material |
| Complete | All of the above are settled |

## The five requirements

| Requirement | Issues | Implemented | Tested | Independently reviewed | Authorization pending | Source unavailable | Complete |
|---|---|---|---|---|---|---|---|
| `authoritative_register` | #4 | Yes | Synthetic | **No** | Register owner | The register was not found | **No** |
| `history_reconciled` | #3, #7 | Yes | Synthetic | **No** | Access to the private folder | The package and the folder were located, but nobody has checked them | **No** |
| `source_identity` | #8 | Yes | Synthetic | **No** | Source reviewer | Nothing | **No** |
| `rights_decided` | #9 | Yes | Synthetic | **No** | Rights owner | Nothing | **No** |
| `trust_boundaries` | #5 | Yes | Synthetic | **No** | Security owner | The historical threat matrix | **No** |

## Each capability

| Issue | Capability | Where | Still blocked by |
|---|---|---|---|
| #3 | Rows, batches, labels, replay without duplicates | `main` | Source (P1) |
| #3 | Comparison with the 18 listed checksums and the nine table pairs | `main` | Source (P1) |
| #3 | Agent 02, Agent 03, Gemini and Perplexity kept apart, waves only quoted | `main` | Source (P1) |
| #3 | Saving and continuing after an interruption | `main` | Review |
| #7 | Assets, occurrences, gaps, restricted folders | `main` | Source (P2) |
| #7 | Changes between walks, completeness receipts, resuming, lineage check | `main` | Source (P2) |
| #7 | A read-only connection to Google Drive | **Not built** | Access (P2), then an owner's approval to connect it |
| #4 | Dry run, compare before write, readback, rollback in memory | `main` | Source (P3) |
| #4 | Signed owner confirmation, complete snapshots, layout and key comparison | `main` | Owner's signature (P3) |
| #4 | Writing to the real register | **Not built, on purpose** | Separate authorization |
| #8 | Immutable identity, conflicts, moved repositories | `main` | Review |
| #8 | A reviewed way back for a blocked source | `main` | Review, and a source reviewer (P5) |
| #8 | Correcting a size that was first reported wrongly | **Not built** | The object stays blocked, which is the safe side |
| #9 | Separate permission for each operation, withdrawal at once | `main` | Rights owner (P5) |
| #9 | Reinstating one permission leaves the others withdrawn | `main` | Rights owner (P5) |
| #5 | Boundary map, capabilities, incidents | `main` | Review |
| #5 | Authority matrix that a test compares with the code | `main` | Review, and the private matrix (P4) |
| #5 | Gate on `e03`, `e04`, `e06` and `e09` | **Not connected** | Work in #17, #20 and #14. `e09` waits for a release |

Not required for L0, but on the same path:

| Issue | Capability | Where | Still blocked by |
|---|---|---|---|
| #10 | Quarantine, rollback, recovery after a crash, live storage right at release | `main` | Review. Real acquisition stays disabled |
| #42 | Offline recovery drill, withdrawal reaches derived records | `main` | Owner decides. Recommended no-go. Remote storage stays disabled |

## Order to unblock

| Step | Who | Decision |
|---|---|---|
| 1. Appoint reviewers who did not write this (#6), governance first | Owner | [5](decisions.md#5-independent-reviewers) |
| 2. Say whether the register exists, and supply the inputs P1 to P4 of the [request](l0-private-inputs.md) | Owner | [6](decisions.md#6-research-register-and-private-originals) |
| 3. Confirm the five requirements of L0 | Owner | [11](decisions.md#11-the-22-readiness-requirements) |
| 4. Run the comparisons privately. Publish only `recovery.reconciliation`, `archive.summary` and `register.report` | Holder of the originals | |
| 5. Accept or refuse each exact commit | Reviewers | |
| 6. Record the evidence for L0 in the ledger of #43 | Qualification owner | |

Steps 1 to 3 do not wait for each other. Step 5 can start for #5, #8 and #9 right after step 1, because they need no private
source except the threat matrix.

## Limits

- This page is written by the author of the changes it lists. It is a status, not an acceptance.
- "Tested" says nothing about real Drive folders, real registers or real signatures. Signatures are HMAC stand-ins.
- A merge, a new commit or a decision makes this page old. [`status.md`](status.md) shows what is on `main` now.
