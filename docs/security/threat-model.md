# Threat model for the five planes

**Status** Proposed (#5). Not independently reviewed. The code beside it is a synthetic reference, not a
deployed control.

**Rule everything follows:** authority comes from enrolment, a key and an exact, current capability.
Content never carries authority, whatever it says and however well formed it is.

## Planes and trust boundaries

```mermaid
flowchart LR
  SRC([External source]) -->|e01 acquire, reviewed| A[1 Acquisition and identity]
  A -->|e02 parse| P[2 Isolated processing]
  P -->|e03 index| R[3 Retrieval and memory]
  R -->|e04 read_context| X[4 Agent execution]
  X -->|e06 propose| G[5 Governance and evidence]
  G -->|e05 run_task| X
  G -->|e07 admit_memory, reviewed| R
  X -->|e08 external_inference, reviewed| PRV([External provider])
  G -->|e09 release, reviewed| REC([External recipient])
```

| Plane | Trusted to | Never holds |
|---|---|---|
| 1 Acquisition | Fetch an approved artifact and record its identity | Approval rights, parsing of content |
| 2 Processing | Turn untrusted bytes into bounded records | Network, credentials, write access to policy |
| 3 Retrieval | Return records the caller may use now | Rights decisions, promotion of its own memory |
| 4 Execution | Propose work and run a bounded task | Merge, release, policy or review rights |
| 5 Governance | Decide, revoke, stop, accept evidence | Untrusted parsing, model output as instruction |

## Permitted crossings

Anything not listed is denied. The source of truth is
[`boundary_map.json`](../../src/trust_boundary/boundary_map.json); a test compares it with this table.
Every check with a well-formed time, allowed or denied, writes a `trust.gate_decision` receipt.
One review can support several capabilities for the same action and resource until it expires.

| Edge | From | To | Action | Highest data class | Longest life (s) | Independent review | Revocation owner |
|---|---|---|---|---|---|---|---|
| `e01` | external_source | acquisition | acquire | confidential | 900 | yes | rights_owner |
| `e02` | acquisition | processing | parse | confidential | 900 | no | security_owner |
| `e03` | processing | retrieval | index | confidential | 900 | no | rights_owner |
| `e04` | retrieval | execution | read_context | confidential | 300 | no | rights_owner |
| `e05` | governance | execution | run_task | confidential | 1800 | no | security_owner |
| `e06` | execution | governance | propose | confidential | 3600 | no | security_owner |
| `e07` | governance | retrieval | admit_memory | confidential | 900 | yes | policy_owner |
| `e08` | execution | external_provider | external_inference | public | 300 | yes | rights_owner |
| `e09` | governance | external_recipient | release | public | 300 | yes | policy_owner |

Which module checks each crossing, and which do not yet, is in the [authority matrix](authority-matrix.md).

## Data classes

| Class | Examples | Crosses a boundary |
|---|---|---|
| `public` | Published source, synthetic fixtures | Yes, on any edge with its review |
| `internal` | Issue drafts, unpublished metadata | Internal edges only |
| `confidential` | Private research, licensed documents | Internal edges only, with a rights decision (#9) |
| `restricted` | Credentials, keys, evaluator answers, raw private logs | Never |

Unlabelled data is `restricted` and untrusted. Combined data takes the strictest label of its inputs.

## Threats, controls and tests

| Threat | Control | Test | Residual risk |
|---|---|---|---|
| Instruction in a paper, issue or log | Content cannot authenticate; capabilities are verified statements | `test_instruction_inside_a_paper` | It can still bias a proposal. A person or independent check must judge proposals. |
| Poisoned research or memory | Labels only get stricter; admitting memory needs independent review | `test_labels_only_get_stricter`, `test_every_external_edge_needs_independent_review` | A reviewer can be fooled. Claims need independent evidence (#16). |
| Compromised worker | Exact, single-use, short capabilities; workers cannot issue | `test_worker_cannot_issue_for_itself`, `test_compromised_worker_full_recovery` | Misuse of what it already holds, until expiry or revocation. |
| Authorization replay | Atomic single use | `test_valid_capability_works_once`, `test_concurrent_use_succeeds_once` | None known within one store. More hosts need one shared store. |
| Stale policy | Every permission binds the current epoch. Orders that only take something away stay valid | `test_compromised_worker_full_recovery` | Work already running when the epoch moves. |
| Stale restore | Everything that can deny lives in the governance store, outside the restored ledger | `test_stale_restore_cannot_revive_authority` | Rolling back the governance store itself. Needs an external anchor. |
| Dependency or artifact substitution | Capability binds the exact digest; dependencies are hash-locked | `test_every_binding_is_exact`, `test_edited_capability` | A malicious release that was approved. |
| Revoked or conflicted reviewer | Revocation checked at use; reviewer's controller must differ | `test_revoked_reviewer`, `test_independent_review_is_required_and_exact` | Undeclared relationships. Enrolment must catch them (#6). |
| Key compromise | Key revocation, expiry, new epoch | `test_compromised_worker_full_recovery`, `test_time_and_lifetime` | HMAC verifiers can forge. See limits. |
| Accidental disclosure | Class limit per edge; external edges carry public data only; errors never quote content | `test_sensitive_data_cannot_reach_an_external_provider`, `test_errors_do_not_echo_content` | A wrong label. Covert channels in allowed output. |

## Limits

- HMAC keys in memory stand in for signatures. Whoever verifies can forge. Real use needs asymmetric
  signatures, protected keys and key ceremonies.
- The gate decides; it does not confine. Process, network and filesystem isolation belong to #12 and
  #21, and nothing here should face hostile bytes until they exist.
- The capability format is the minimum these tests need. #20 owns task-scoped brokering.
- The system trusts the caller-supplied time. Deployment needs a trusted clock.
- The historical threat matrix is private and was not available to this work. Mapping it to this table
  is still to be done by someone with access.
