# Independent verifier (#24)

Answers one question: **does the evidence for this scope, at this exact commit, meet the policy, and has
an independent reviewer accepted it?** Schemas: `schemas/verdict/`.

A decision grants nothing. Its `authority` field can only be `NONE`.

## Who does what

| Party | Role | Statement |
|---|---|---|
| Policy owner | `policy_owner` | `verdict.policy`: requirements, environment, maximum age, review domains |
| Producer | `evidence_producer` | `verdict.evidence`: one result. No field for a verdict |
| Collector | `evidence_collector` | `verdict.inventory`: pages and items it expected and received |
| Reviewer | `reviewer` | Recorded in the register (#6) |
| Verifier | `verifier`, and no other role | `verdict.decision` |

The verifier shares no controller with a producer, the collector or a reviewer. A reviewer shares none
with a producer or the collector either (`review_not_separate`): the register only knows the authors of
the change, and somebody else may have run the checks. The collector is not a producer. Governance registers the policy by appending it to the governance store; the verifier has no
call that writes one.
Separation uses the known history of each controller. This applies to the verifier, reviewers, and
the people who made or collected the evidence.

## Truth table

Rows are checked from the top.

| Situation | Outcome |
|---|---|
| Policy missing, forged, expired, superseded or for another repository | Refused, nothing recorded |
| Inventory incomplete, evidence refused, parties not separate, commit superseded, or stopped | `NO_DECISION`. A failure seen anyway is listed as `violation_observed` |
| Everything above in order, and a requirement violated | `FAIL`, with or without a review |
| A requirement unresolved, or no independent acceptance | `NO_DECISION` |
| Every requirement satisfied and independently accepted | `PASS`, until `valid_until` |

One requirement, by its runs:

| Runs | Status | Reason |
|---|---|---|
| All finished, all succeeded | `SATISFIED` | |
| All finished, all failed | `VIOLATED` | |
| None | `UNRESOLVED` | `evidence_absent` |
| Finished runs differ, retries included | `UNRESOLVED` | `attempts_disagree` |
| An attempt has no record, though a later one does | `UNRESOLVED` | `attempt_missing` |
| Two different receipts for one run, attempt and job | `UNRESOLVED` | `evidence_conflicting` |
| One timed out or still running | `UNRESOLVED` | `evidence_inconclusive` |
| Canceled or skipped, nothing else | `UNRESOLVED` | `evidence_inconclusive` |
| Canceled or skipped beside a finished run | As the finished run | `run_not_counted` |

An exact duplicate counts once and is noted as `evidence_duplicated`.

## Reason codes that block

| Code | Meaning |
|---|---|
| `inventory_page_missing`, `inventory_page_conflict`, `inventory_truncated`, `inventory_count_mismatch` | The collector did not see everything |
| `inventory_evidence_missing`, `inventory_evidence_unlisted` | What was listed is not what was supplied |
| `inventory_evidence_dropped` | An earlier decision on this commit used evidence that is no longer listed |
| `evidence_stale_revision`, `evidence_subject_mismatch`, `evidence_scope_mismatch` | About something else |
| `evidence_environment_mismatch` | For example a hosted result offered for a physical machine |
| `artifact_missing`, `artifact_altered` | The bytes are absent or do not match, or a finished run names no artifact |
| `artifact_withdrawn` | The artifact was revoked, or `standing(digest, now)` says its sources no longer hold |
| `evidence_<code>`, `inventory_<code>` | The statement was refused with that shared code, such as `digest_mismatch` or `unauthenticated` |
| `subject_superseded`, `stopped`, `verifier_not_authorized`, `identity_not_separate` | As named |

## Asking again without a failure

Evidence used in one decision has to be listed in every later one for the same scope and commit. Otherwise
a failure would disappear by leaving it out. It may go once it is too old for the policy, was revoked with
its producer or key, answers no requirement of the current policy, or belongs to an earlier policy epoch.

## Use

Call `require_pass(decision, current_commit=…, now=…)` at the moment of use. It refuses a decision that
was replaced, has expired, belongs to another commit, policy or epoch, or rests on anything revoked
since: a person, a signing key, evidence, an artifact, or a review that has moved on.
A version 1.1 decision also checks the issuing verifier's controller history against the recorded
producer and collector identities at reuse. Another verifier reading the decision still checks
the issuing verifier's affiliations. Legacy decisions retain the conservative reviewer check against
every named party.

Earlier decisions are never overwritten: each new one is a further revision. A new decision may replace a
revoked one.

## Limits

- `current_commit` and the artifact bytes must be fetched by the verifier. The code cannot tell where a
  caller got them.
- A record says what a producer claims happened. The verifier checks that the claim is intact, complete
  and consistent, not that the run took place.
- HMAC stands in for signatures (#5), so separate signing contexts are modelled, not enforced.
- `shared_control` lists pairs of roles that one controller holds, such as author and producer. These pairs
  do not block. Whoever relies on the verdict has to weigh them.
- Evidence that was refused, for example because its log was missing, is not remembered. Only the collector's
  inventory shows it.
- A review names the changed paths the coordinator listed. The verifier does not compare them with the diff.
