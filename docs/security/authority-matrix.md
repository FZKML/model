# Authority matrix

**Status** Proposed (#5). Not independently reviewed. It describes the code and grants nothing.

The source of truth is [`authority_matrix.json`](../../src/trust_boundary/authority_matrix.json). A test compares
it with this page, with the [boundary map](../../src/trust_boundary/boundary_map.json) and with the calls in `src/`.
A new check that is not listed here fails the test. The data flow is drawn in the [threat model](threat-model.md).

## Crossings

Every crossing needs a capability from governance. **Permitted** means that is enough. **Approval required** means an
independent review as well. Everything else is prohibited.

| Edge | Action | Decision | Checked in | Note |
|---|---|---|---|---|
| `e01` | `acquire` | Approval required | `src/intake/lifecycle.py` | Also needs live acquisition and storage rights. |
| `e02` | `parse` | Permitted | `src/parsing/service.py` | Also needs a live indexing right. |
| `e03` | `index` | Permitted | Not connected | src/parsing/service.py and src/retrieval/ check rights, but spend no capability (#17). |
| `e04` | `read_context` | Permitted | Not connected | src/retrieval/ checks rights on every read, but spends no capability (#17). |
| `e05` | `run_task` | Permitted | `src/broker/broker.py` | The capability becomes a lease that ends with it. |
| `e06` | `propose` | Permitted | Not connected | src/broker/ and src/patches/ use a lease from e05 instead (#20, #14). |
| `e07` | `admit_memory` | Approval required | `src/memory/store.py` | Also needs live storage rights and a qualified reviewer. |
| `e08` | `external_inference` | Approval required | `src/gateway/gateway.py` | The only transport refuses to send. |
| `e09` | `release` | Approval required | Not connected | Nothing in this repository releases anything (#33). |

**Not connected** means that no module asks the gate for this crossing yet. The gate would decide it correctly, but
nothing makes a caller go through it. These four are open gaps:

- `e03` and `e04`: rights are checked on every use. The class limit, the single use and the receipt are missing.
- `e06`: a proposal is bound to a lease and its budget. It leaves no gate receipt.
- `e09`: there is nothing to release, and nothing may be released before #33.

## Signed statements

| Plane | Meaning |
|---|---|
| governance | The code refuses a signer from another plane |
| holder | The signer must hold the capability or the lease |
| any | The code checks the role but not the plane |

A statement that grants something must come from governance. Statements accepted from any plane only ask, report a
claim that is checked later, or take something away.

| Statement | Roles | Plane | Effect | Checked in |
|---|---|---|---|---|
| `trust.capability` | `capability_issuer` | governance | grants | `src/trust_boundary/gate.py` |
| `trust.request` | `capability_holder` | holder | asks | `src/trust_boundary/gate.py` |
| `trust.request` | `capability_holder` | holder | asks | `src/broker/broker.py` |
| `trust.review` | `reviewer` | governance | grants | `src/trust_boundary/review.py` |
| `trust.review` | `policy_owner` | governance | grants | `src/trust_boundary/incident.py` |
| `rights.grant` | `rights_reviewer` | governance | grants | `src/policy/engine.py` |
| `rights.request` | `rights_requester` | any | asks | `src/policy/engine.py` |
| `task.action` | `capability_holder` | holder | asks | `src/broker/broker.py` |
| `task.order` | `capability_issuer`, `policy_owner`, `security_owner` | governance | withdraws | `src/broker/broker.py` |
| `task.order` | `capability_holder` | holder | withdraws | `src/broker/broker.py` |
| `task.order` | `capability_holder` | holder | claims | `src/task_pipeline/checkpoints.py` |
| `pipeline.checkpoint_permit` | `policy_owner` | governance | grants | `src/task_pipeline/checkpoints.py` |
| `acquisition.order` | `policy_owner`, `reviewer`, `rights_reviewer` | any | withdraws | `src/intake/lifecycle.py` |
| `admission.withdrawal` | `policy_owner` | any | withdraws | `src/memory/store.py` |
| `inference.profile` | `policy_owner` | governance | grants | `src/gateway/gateway.py` |
| `worker.image` | `image_signer` | governance | grants | `src/worker/runner.py` |
| `model.qualification` | `reviewer` | governance | grants | `src/model_manifest/verify.py` |
| `model.attestation` | `model_builder` | any | claims | `src/model_manifest/verify.py` |
| `verdict.policy` | `policy_owner` | governance | grants | `src/verifier/verifier.py` |
| `verdict.inventory` | `evidence_collector` | any | claims | `src/verifier/verifier.py` |
| `verdict.evidence` | `evidence_producer` | any | claims | `src/verifier/verifier.py` |
| `reviewer.appointment` | `policy_owner` | governance | grants | `src/reviewer/register.py` |
| `reviewer.conflict` | `policy_owner` | governance | withdraws | `src/reviewer/register.py` |
| `reviewer.request` | `review_coordinator` | governance | asks | `src/reviewer/register.py` |
| `reviewer.decision` | `reviewer` | governance | grants | `src/reviewer/register.py` |
| `reviewer.resolution` | `policy_owner` | governance | grants | `src/reviewer/register.py` |
| `eval_request.access` | `eval_author`, `eval_candidate`, `eval_custodian`, `eval_runner`, `eval_scorer` | any | asks | `src/eval_isolation/custody.py` |
| `source.resolution` | `source_reviewer` | governance | grants | `src/source_identity/resolution.py` (planned) |
| `register.confirmation` | `register_owner` | governance | grants | `src/register/confirmation.py` (planned) |
| `unsafe.review` | `reviewer` | governance | grants | `src/os_assurance/unsafe_review/authority.py` (planned) |
| `reviewer.evidence` | `review_coordinator` | governance | withdraws | `src/reviewer/register.py` (planned) |

`planned` rows belong to proposed changes for #8, #4, #33 and #6.

## Independent reviews outside the map

| Reviewed action | Checked in |
|---|---|
| `source_review` | `src/intake/lifecycle.py` |
| `security_review` | `src/intake/lifecycle.py` |
| `publish` | `src/intake/lifecycle.py` |
| `accept_claim` | `src/claim_graph/assess.py` |
| `accept_patch` | `src/patches/repairs.py` |
| `edit_protected_path` | `src/patches/repairs.py` |

## Prohibited

| Never | Refused with | Test |
|---|---|---|
| Any crossing the map does not list | `no_such_edge` | `test_only_mapped_crossings_exist` |
| Restricted data over any edge | `data_class_exceeded` | `test_restricted_data_is_refused_on_every_edge` |
| Data that is not public over an external edge | `data_class_exceeded` | `test_sensitive_data_cannot_reach_an_external_provider` |
| Using a capability from another plane | `holder_mismatch` | `test_only_the_mapped_plane_can_use_an_edge` |
| Using one edge's capability for another edge's action | `no_such_edge` | `test_a_capability_stays_on_its_own_edge` |
| Issuing a capability outside governance | `issuer_outside_governance` | `test_no_other_plane_can_issue` |
| Taking content as authority, however well formed | `unauthenticated` | `test_well_formed_capability_without_a_key` |
| Using one kind of statement as another | `wrong_statement_kind` | `test_no_statement_can_stand_in_for_another` |
| Reviewing the work of one's own controller | `reviewer_not_independent` | `test_independent_review_is_required_and_exact` |
| Using a capability twice | `capability_replayed` | `test_valid_capability_works_once` |
| Acting on anything revoked | `revoked` | `test_revoking_any_part_ends_the_permission` |
| Any crossing while stopped | `stopped` | `test_stopping_closes_every_edge` |
| Resuming after one's own incident | `reviewer_not_independent` | `test_approver_must_not_be_involved` |
| Verifying with a second role | `verifier_not_separate` | `test_a_verifier_holds_no_other_role` |
| Running a worker outside the mock boundary | `execution_disabled` | `test_only_a_mock_is_accepted` |

## Limits

- Stopping, revoking and raising the epoch need no signature. Any code that holds the store can do them. They only
  take something away. Resuming needs a policy owner's approval.
- The comparison reads the source code. It shows that a check is there, not that every path reaches it.
- The rights operations have their own table in [the policy README](../../src/policy/README.md).
