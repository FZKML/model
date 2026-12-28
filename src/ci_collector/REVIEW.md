# For an independent reviewer of the collector (#26)

**Status: not independently reviewed. #26 stays open.** The producer of the code wrote this page and the tests. Take it as
a list of claims to break. The separate cases of #27 are in [results.md](../../docs/verification/ci/results.md).

```bash
python3 tools/run_tests.py test_ci_receipt test_ci_history test_ci_download test_ci_patch test_ci_report
```

## Claims

All tests are offline, against an invented GitHub. `R` is `tests/test_ci_receipt.py`, `H` is `tests/test_ci_history.py`.

| Situation | Claimed result | Test |
|---|---|---|
| Failed, then green | The old attempt is `FAIL`. The new one lists the failure | R `test_green_retry_keeps_the_failure` |
| Cancelled, timed out, stale or neutral, for the run, one job or both | Never `PASS` | H `test_each_attempt_that_did_not_finish_well` |
| A superseded attempt | `NO_DECISION`, `newer_attempt_exists` | R `test_old_green_attempt_does_not_outlive_a_newer_one` |
| A page is missing, repeated, changed or miscounted | `INCOMPLETE`, `CONTRADICTORY` or refused | R `test_pages_are_all_read_or_reported`, H `test_three_pages`, `test_a_page_served_twice`, `test_lists_that_change_or_do_not_add_up`, `test_a_total_that_is_missing_or_no_number` |
| A required job or check is missing or skipped | `NO_DECISION` | R `test_missing_and_skipped_required_jobs`, `test_missing_metadata_is_incomplete` |
| A conditional skip | Expected, but satisfies nothing | R `test_optional_skip_is_not_a_missing_result`, `test_optional_skip_never_satisfies_a_required_context` |
| The same job twice | `CONTRADICTORY` | R `test_duplicate_job_is_contradictory` |
| The same receipt twice | Stored once | H `test_the_same_receipts_again`, `test_two_collectors_at_once` |
| A changed receipt of a stored attempt | Refused | R `test_journal_is_append_only`, H `test_the_past_cannot_be_retold` |
| Another commit: check, job, artifact or attempt | `CONTRADICTORY` or refused | H `test_a_check_of_another_commit`, `test_an_artifact_of_another_run`, `test_an_attempt_of_something_else` |
| Another run, repository or workflow | `CONTRADICTORY` or refused | H `test_a_job_of_another_run`, `test_a_run_of_another_repository`, `test_an_attempt_of_something_else` |
| Other workflow bytes than the contract | `NO_DECISION`, `contract_unknown` | R `test_contract_must_match_the_workflow_bytes` |
| Stale head, base, patch or test scope | `NO_DECISION` | R `test_stale_or_unknown_head`, `test_moved_or_unknown_base`, `tests/test_ci_patch.py` |
| An expired artifact | `INCOMPLETE` | R `test_expired_artifact` |
| An artifact without run, digest, size, name or date | `INCOMPLETE`, unusable as evidence, or refused | H `test_an_artifact_that_does_not_name_its_run`, `test_incomplete_artifact_metadata` |

## Try to break

- An answer in which GitHub's own fields disagree in a way that no rule names. Version 1.2.0 closed five of these, listed
  below, and there may be more.
- A real retry, a fork's pull request and a run with artifacts. No run of FZKML/model has a retry or an artifact, so
  none was collected live.
- Whether a reason is missing that a careful reader would want before trusting a `PASS`.

## Found by the producer in version 1.1.0

Each of these could still end in `PASS`:

| Defect | Now |
|---|---|
| Attempts with different workflow ids, events, trees or repositories | `wrong_run` |
| A job that names another run | `job_from_another_attempt` |
| A check run for another commit in the list. It never satisfied a required check | `check_from_another_commit` |
| An artifact that does not say which run made it | `artifact_source_unknown` |
| A run that ends before it starts | `run_ends_before_start` |

No sign that GitHub ever sent such an answer.

## Open

- An independent reviewer for `ci_security` (#6).
- Six controls of #27 are not assessed on the collector: it reads no artifact bytes or logs. That stays switched off
  until the owner decides otherwise.
- Policy at run time is unknown for every real run, because nobody takes snapshots.
