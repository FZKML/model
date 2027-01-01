# Acceptance criteria and evidence

Written by the session that wrote most of this code, so it is a map and **not an acceptance**. Every item that needs
an independent person is open. Every worker is a mock and all input is synthetic. A test proves that names in this
file exist.

**Shown** means that a test in this repository shows it with a mock. **Open** means that nothing shows it.

## #145 Rehearsal of a brokered task

| Criterion | State | Evidence |
|---|---|---|
| Job bound to grant, source, settings and expiry | Shown | `test_every_step_is_recorded_and_bound`, `test_only_the_brokers_decision_for_this_job` |
| Real input or a real backend refused before anything is read | Shown | `test_real_input_and_real_workers_before_anything_is_read` |
| Output digest, patch scope, reference to the evidence | Shown | `test_evidence_that_belongs_to_another_task`, `test_the_task_pipeline`, `test_proposals` |
| Explicit states, quarantine, release on error, repeatable | Shown | `test_asking_again_does_nothing_twice`, `test_killed_at_every_durable_step`, `test_killed_at_every_step` |
| Expired grant | Shown | `test_an_expired_grant` |
| Second writer | Shown | `test_two_tasks_side_by_side`, `test_a_proposal_while_a_worker_runs` |
| Other digest, invalid path | Shown | `test_other_bytes_than_asked_for`, `test_edits_that_do_not_belong` |
| Release authenticated and checked against the lease holder before work | Shown | `test_the_release_is_for_this_lease` |
| Parse-and-edit preflight refuses protected edits before reading the source or opening a worktree | Shown | `test_preflight_leaves_protected_paths_unopened` |
| The edit is fixed before a callback can change the caller's mapping | Shown | `test_preflight_captures_the_edit_bound_to_the_grant` |
| Parser quarantine, timeout, end while collecting | Shown | `test_a_quarantined_document`, `test_time_and_resources_run_out`, `test_cancelled_while_collecting` |
| 100 tasks in a row measured | Shown | [README](README.md#measured) |
| What a mock cannot show | Written | [README](README.md#what-the-mock-cannot-show) |
| Independent acceptance | **Open** | Needs a person |

Kinds of work, each from its plan to its text: `test_bug_fix`, `test_test_driven_feature`,
`test_a_repair_that_extends_a_test`, `test_refactoring`, `test_documentation`, `test_dependency_change`.

From a model's tool call to supervised work (#19, #20, #21, #145):

| Criterion | Evidence |
|---|---|
| A tool call starts nothing by itself | `test_a_repair`, `test_the_lease_alone_is_not_enough` |
| Only a lease granted for this one suggestion | `test_a_lease_for_something_else`, `test_whoever_may_write_may_not_ask` |
| Content, plan, base or receipt swapped | `test_the_plan_or_the_content_was_swapped`, `test_a_base_that_has_moved`, `test_a_reply_that_the_gateway_did_not_record` |
| Never twice, also after a kill at every write | `test_only_once`, `test_killed_at_every_step_of_the_work` |

## Failures and interruptions

| Case | Evidence |
|---|---|
| Tasks at the same time, overlapping leases | `test_a_proposal_while_a_worker_runs`, `test_another_process_on_the_same_records`, `test_concurrent_writers` |
| Expired permission | `test_an_expired_grant`, `test_permission_that_ends_while_testing` |
| Executor stops answering | `test_an_executor_that_stops_answering`, `test_a_silent_executor_loses_its_permission` |
| Revoked while running | `test_permission_that_ends_while_testing`, `test_stop_during_a_run` |
| Worker does not start | `test_a_worker_that_does_not_start`, `test_refused_at_startup_never_runs` |
| Parser fails | `test_a_quarantined_document`, `test_a_document_that_makes_the_worker_break` |
| Resources run out | `test_time_and_resources_run_out`, `test_exhausted_budget_ends_the_lease` |
| Damaged results | `test_damaged_evidence`, `test_a_worker_that_lies` |
| Cleanup fails | `test_a_copy_that_cannot_be_deleted`, `test_a_worker_that_does_not_go_away` |
| Recovery is interrupted | `test_recovery_killed_at_every_step`, `test_recovery_that_is_killed_as_well` |
| Nobody knows whether it stopped | `test_expiry_does_not_free_the_paths`, `test_governance_can_confirm_that_it_stopped` |

## #12 Bounded parsing

| Criterion | State | Evidence |
|---|---|---|
| Oversize, ambiguous encoding, timeout, malformed, duplicate path | Shown | `test_oversize`, `test_ambiguous_encoding`, `test_timeout_then_valid_retry`, `test_damaged_archives`, `test_duplicate_and_colliding_paths` |
| A valid retry gives the same digest | Shown | `test_timeout_then_valid_retry` |
| Limit table and quarantine receipts | Shown | `test_limit_table_matches_the_code`, `test_receipts_hold_no_content` |
| Archive listings checked against the source | Shown for stored members | `test_both_readings_agree`, `test_a_worker_that_lies`, `test_a_worker_that_hides_an_unsafe_archive` |
| Compressed archives | Refused | `test_what_cannot_be_checked`, `test_an_archive_that_cannot_be_checked` |
| Independent evidence of containment | **Open** | Needs a host (#22) and a person |

## #20 Capability broker

| Criterion | State | Evidence |
|---|---|---|
| Overlap, path escape, replay, budget, text from documents | Shown | `test_overlapping_second_writer_stops_and_disjoint_work_continues`, `test_path_escape`, `test_replayed_nonce`, `test_exhausted_budget_ends_the_lease`, `test_instructions_in_retrieved_text` |
| Readers go on | Shown | `test_readers_go_on_while_a_writer_works` |
| Transition table, redacted denials | Shown | `test_transition_table_matches_the_code`, `test_denials_are_redacted` |
| Paths stay owned while it is unknown who still writes | Shown | `test_one_writer_at_any_time` |
| Independent review of [the packet](../broker/review-packet.md) | **Open** | Needs a person, on a new revision |

## #21 Disposable workers

| Criterion | State | Evidence |
|---|---|---|
| Writable source, network, wrong image, unexpected output | Shown | `test_started_worker_must_match`, `test_modified_input`, `test_image_identity`, `test_unexpected_output` |
| Interrupted jobs leave nothing to reuse | Shown | `test_killed_process_leaves_nothing_reusable`, `test_recovery_after_a_kill_at_every_step` |
| The same on a real boundary | **Open** | The runner accepts only a mock |
| Independent containment decision | **Open** | Needs a measured host and a person |

## #22 Execution host

| Criterion | State | Evidence |
|---|---|---|
| Missing reset, shared credentials or devices disqualify, unknown stays unknown | Shown | `test_isolation_decision.py` |
| Missing, old or contradictory evidence and partial judges decide nothing | Shown in the pull request for #22 | `test_isolation_qualification.py` |
| Measurements, choice of a machine, sign-off | **Open** | [The owner decides](../../docs/infra/isolation/owner-decision.md) |

## #23 Supervised patches

| Criterion | State | Evidence |
|---|---|---|
| Dirty base, link out of the scope, workflow edit, concurrent update, interrupted cleanup | Shown | `test_dirty_base`, `test_a_link_in_the_repository`, `test_workflow_edit_needs_its_own_review`, `test_concurrent_update_and_stale_writer`, `test_interrupted_cleanup` |
| An unrelated green run proves nothing | Shown | `test_evidence_must_show_this_repair`, `test_damaged_evidence` |
| Packet from failure to patch to regression test | Shown with invented outcomes | `test_repair_packet`, `test_a_repair_that_extends_a_test` |
| Replay by someone else | **Open** | Needs a person. `replay` checks trees, not tests |
| Tests that really ran | **Open** | Needs a real worker |
