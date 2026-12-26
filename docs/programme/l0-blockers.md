# What blocks L0 Research Intelligence

**L0 is blocked. None of its five requirements is complete.** The code for all of them exists and passes its tests on
invented data. What is missing now is not code: private sources, an owner's decisions and independent reviewers.

State on 2026-12-25. "In review" is in an open pull request and not in `main`. The requirements are those of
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
| `authoritative_register` | #4 | Yes, part in review | Synthetic | **No** | Register owner | The register | **No** |
| `history_reconciled` | #3, #7 | Yes, part in review | Synthetic | **No** | Access to the private folder | The package and the folder | **No** |
| `source_identity` | #8 | Yes, part in review | Synthetic | **No** | Source reviewer | Nothing | **No** |
| `rights_decided` | #9 | Yes, part in review | Synthetic | **No** | Rights owner | Nothing | **No** |
| `trust_boundaries` | #5 | Yes, part in review | Synthetic | **No** | Security owner | The historical threat matrix | **No** |

## Each capability

| Issue | Capability | Where | Still blocked by |
|---|---|---|---|
| #3 | Rows, batches, labels, replay without duplicates | `main` | Source (P1) |
| #3 | Comparison with the 18 listed checksums and the nine table pairs | [#111](https://github.com/FZKML/model/pull/111) | Source (P1) |
| #3 | Agent 02, Agent 03, Gemini and Perplexity kept apart, waves only quoted | [#111](https://github.com/FZKML/model/pull/111) | Source (P1) |
| #3 | Saving and continuing after an interruption | [#111](https://github.com/FZKML/model/pull/111) | Review |
| #7 | Assets, occurrences, gaps, restricted folders | `main` | Source (P2) |
| #7 | Changes between walks, completeness receipts, resuming, lineage check | [#109](https://github.com/FZKML/model/pull/109) | Source (P2) |
| #7 | A read-only connection to Google Drive | **Not built** | Access (P2), then an owner's approval to connect it |
| #4 | Dry run, compare before write, readback, rollback in memory | `main` | Source (P3) |
| #4 | Signed owner confirmation, complete snapshots, layout and key comparison | [#115](https://github.com/FZKML/model/pull/115) | Owner's signature (P3) |
| #4 | Writing to the real register | **Not built, on purpose** | Separate authorization |
| #8 | Immutable identity, conflicts, moved repositories | `main` | Review |
| #8 | A reviewed way back for a blocked source | [#95](https://github.com/FZKML/model/pull/95) | Review, and a source reviewer (P5) |
| #8 | Correcting a size that was first reported wrongly | **Not built** | The object stays blocked, which is the safe side |
| #9 | Separate permission for each operation, withdrawal at once | `main` | Rights owner (P5) |
| #9 | Reinstating one permission leaves the others withdrawn | [#90](https://github.com/FZKML/model/pull/90) | Rights owner (P5) |
| #5 | Boundary map, capabilities, incidents | `main` | Review |
| #5 | Authority matrix that a test compares with the code | [#98](https://github.com/FZKML/model/pull/98) | Review, and the private matrix (P4) |
| #5 | Gate on `e03`, `e04`, `e06` and `e09` | **Not connected** | Work in #17, #20 and #14. `e09` waits for a release |

Not required for L0, but on the same path:

| Issue | Capability | Where | Still blocked by |
|---|---|---|---|
| #10 | Quarantine, rollback, recovery after a crash, live storage right at release | `main` and [#103](https://github.com/FZKML/model/pull/103) | Review. Real acquisition stays disabled |
| #42 | Offline recovery drill, withdrawal reaches derived records | `main` and [#121](https://github.com/FZKML/model/pull/121) | Owner decides. Recommended no-go. Remote storage stays disabled |

## Order to unblock

1. Merge or reject the open pull requests above. They can go in any order.
2. Give access to the inputs P1 to P4 in the [request](l0-private-inputs.md).
3. Run the comparisons privately. Publish only `recovery.reconciliation`, `archive.summary` and `register.report`.
4. Appoint reviewers who did not write this (#6), and let them accept or refuse each exact commit.
5. Only then record evidence for L0 in the ledger of #43.

Step 4 can start now for #5, #8 and #9, because they need no private source except the threat matrix.

## Limits

- This page is written by the author of the changes it lists. It is a status, not an acceptance.
- "Tested" says nothing about real Drive folders, real registers or real signatures. Signatures are HMAC stand-ins.
- A merge, a new commit or a decision makes this page old. Check the pull requests before relying on it.
