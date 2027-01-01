# CI receipts (#26)

Records what GitHub's metadata says about each attempt of a run, then judges it. Schemas:
`schemas/ci_receipt/`. Only GET requests, on an allowlist of metadata paths. Logs, artifact bodies,
re-runs and dispatches are refused with `endpoint_not_allowed`.

| Record | Says | Never says |
|---|---|---|
| `ci_receipt.receipt` | What was visible for one attempt, and whether the collection was complete | Whether it is good |
| `ci_receipt.decision` | `PASS`, `FAIL` or `NO_DECISION` for that attempt, with reasons | Anything about cryptography, privacy, isolation or hardware |

[REPORT.md](REPORT.md) describes the sealed `ci_receipt.investigation` used for offline triage.

[EVIDENCE.md](EVIDENCE.md) describes code for artifact and log bytes that is switched off and not used here.

## Decision

Checked from the top.

| Situation | Outcome |
|---|---|
| Collection `CONTRADICTORY` | `NO_DECISION` |
| A job or required check failed. More metadata cannot undo it | `FAIL` |
| Collection `INCOMPLETE`, or the run itself did not succeed | `NO_DECISION` |
| Workflow bytes, head freshness or required checks at run time unknown | `NO_DECISION` |
| A newer attempt or commit exists, or the pull request's base moved or is not supplied | `NO_DECISION` |
| Two apps report on one required name and disagree | `NO_DECISION` |
| The same required check has a later result on this commit that is not a success | `NO_DECISION` |
| A pull request run without the patch it tested, the patch now or the expected test scope, or any of them differs | `NO_DECISION` |
| An expected artifact is missing, ambiguous, unbound to a retried attempt or has another digest | `NO_DECISION` |
| Everything ran as expected, but no independent acceptance | `NO_DECISION` |
| The same, independently accepted | `PASS` |

A green retry keeps its failure: `earlier_failures` lists it and the reasons include
`earlier_attempt_failed`. The verifier in #24 is stricter and leaves differing attempts unresolved.
Its answer wins, because `PASS` needs its acceptance.

A skipped optional job is `AS_EXPECTED`. It never satisfies a required check.
A current job's required check must match the job's check ID. A green check from a prior
attempt cannot fill that slot.

## What can be seen

| Field | Source | If missing |
|---|---|---|
| Repository, workflow, run and attempt ids, event, actor type | Run, each attempt | Refused |
| Commit, tree, workflow and called-workflow blobs | Run, contents | `INCOMPLETE` |
| Workflow and toolchain file of a pull request run | Head and base. The run uses a merge commit that the metadata does not name, so the file counts only if both hold the same one | `workflow_version_unknown`, or toolchain unknown |
| Jobs, steps, runner labels, checks and their app | Every page, counted against the total | `INCOMPLETE` |
| Pull request base and head | Run. Shown as they are now. Empty for forks and closed pull requests | `NO_DECISION`, also if the head is not the commit that ran |
| Artifact names, digests, expiry | Artifact list | Expired, or past its date, gives `NO_DECISION` |
| Required checks **now** | Branch protection and rulesets, read separately | Unknown, never "none". Only GitHub's explicit "Branch not protected" counts as none |
| Required checks **then** | Only from equal snapshots before the start and after the end | `policy_at_run` unknown |
| Lane plan, merge commit, SBOM and attestation contents | Not in metadata | Listed under `unavailable` |

The artifact endpoint is run-scoped. After a retry, an artifact without explicit attempt
attribution is omitted from the attempt's artifact list and `artifact_attempt` is listed
under `unavailable`. GitHub's ordinary run artifact metadata does not supply that link.
Legacy receipts with run-wide artifact lists stay readable and cannot satisfy an
attempt-specific artifact requirement for a retried run.

## When the metadata disagrees

| Situation | Result |
|---|---|
| A retry begins, a job ends or the run disappears during collection | Refused: `run_changed_while_reading`, `run_unavailable`. Collect again |
| More items than the stated total, or one id twice | `CONTRADICTORY` |
| A job and its check run differ in name, status or conclusion | `CONTRADICTORY`, `job_and_check_differ` |
| A conclusion for something that has not ended | `CONTRADICTORY`, `conclusion_before_end` |
| An artifact names another run or commit | `CONTRADICTORY`, `artifact_from_another_run` |
| An artifact does not name its run and commit | `INCOMPLETE`, `artifact_source_unknown` |
| An artifact reports an impossible attempt number | `CONTRADICTORY`, `artifact_attempt_invalid` |
| A job names another run, attempt or commit | `CONTRADICTORY`, `job_from_another_attempt` |
| A check run is for another commit | `CONTRADICTORY`, `check_from_another_commit` |
| A run ends before it starts | `CONTRADICTORY`, `run_ends_before_start` |
| An attempt differs from the run in repository, workflow id or path, event, commit or tree | Refused: `wrong_run` |
| A receipt reaches the journal before its earlier attempts | Refused: `earlier_attempt_missing` |
| A receipt says an earlier attempt ended differently from the stored one | Refused: `immutable_attempt` |

Collectors may run at the same time on one journal. The first one stores, the others find nothing new.

```bash
python3 tools/run_tests.py test_ci_history
```

## Interface for #27

Everything is offline through `Transport.get(path, params) -> Response`.

- `tests/gen/ci_receipt.py`: `World`, a synthetic GitHub. Change its data to break something.
- `collect(transport, repository, run_id, observed_at=…, snapshots=…, refuse=…)`: one receipt per attempt.
- `decide(receipt, created_at=…, contract=…, current_head=…, current_base=…, expected_artifacts=…, tested_patch=…, current_patch=…, expected_scope=…, lanes=…, other_contracts=…, acceptance=…)`.
- `Journal(ledger).record(receipts)`: refuses incomplete receipts and any change to a stored attempt or its
  artifacts. Artifacts added by a retry or removed by expiry are not a change.
- Fixtures: `tests/fixtures/ci_receipt/`.

| Control | Entry point | Here |
|---|---|---|
| Download | `fetch`, used by `HttpsTransport.get` | See below. The live transport reads metadata JSON only, at most 8 MiB an answer |
| Decompression | None | Artifact bodies are never fetched |
| Digest admission | `fzkml_common.verify`, `Journal.record` | Of receipts. Artifact digests are copied from GitHub, not checked against bytes |
| Redaction | `adapters.core.refuse_secrets`, passed as `refuse` | Refuses the whole receipt. Nothing is masked |
| Checkpoint and resume | `Journal.record` | Whole receipts only. An interrupted collection starts again |
| Receipt parsing | `fzkml_common.loads`, `load` | Shared contract |
| Attribution | `run.actor`, `checks[].app_id` in the receipt | Account id and type, never a name |
| Telemetry | `adapters.core.read_sidecar`, `project` | A refused sidecar never changes job status |
| Exit status | `run.conclusion`, `jobs[].conclusion`, `decide` | GitHub's conclusions. Process exit codes are in logs, which are not read |

These tests are the producer's own. They are not the independent controls #27 asks for.

## Download

`fetch(exchange, url, limit=…, destinations=…, token=…)` is the only way out. It returns a whole answer or
raises `ContractError`. `exchange` sends one GET and follows nothing: `HttpsExchange` for real, a function in
tests.

| Rule | Code |
|---|---|
| HTTPS only, and only to the origins the caller names, compared by host and port. Checked before each request | `destination_refused` |
| At most five redirects. `HttpsTransport` follows none, so a renamed repository is refused | `redirect_refused` |
| The token and the caller's headers go to the first origin. After one redirect elsewhere they are gone for good | |
| No redirect to an address that contains the token | `credential_in_url` |
| Reading stops at the limit. A larger stated size is refused before reading | `too_large` |
| No compressed answer, no conflicting or false length | `encoded_response`, `ambiguous_response` |
| A cut connection or short body starts again from the first byte, three times at most | `download_interrupted` |
| One time limit covers all redirects and attempts | `download_timeout` |

Time is checked before each request and after each chunk, so it can be exceeded by one wait for the network
(20 seconds). An answer without a length, on a connection that simply closes, cannot be told from a cut one:
metadata must then still parse as JSON, and an artifact would need its digest. A repeated attempt can read the
limit again.

`GH_TOKEN` is optional for public metadata. With the `gh` command line: `GH_TOKEN=$(gh auth token)`.

```bash
python3 tools/run_tests.py test_ci_download
```

## Exact patch

Evidence for a pull request counts for one repository, base commit, head commit, patch digest and test scope.
The decision (version 1.1.0) names them under `subject`. Version 1.0.0 records still load.

| Supplied by the caller | Made with | Refused or undecided |
|---|---|---|
| `tested_patch` | `patch(checkout, repository, base, head)` for the receipt's base and head | `tested_patch_unknown`, `patch_of_another_subject` |
| `current_patch` | The same for the pull request now | `current_patch_unknown`, `stale_patch` |
| `expected_scope` | `scope(payload)`: event, workflow blobs and the jobs that were not skipped | `scope_unknown`, `scope_changed` |

`patch` reads Git objects. It starts at the merge base, like a pull request, and hashes every changed path, mode
and blob, not diff text. A branch name or short id raises `moving_reference`. Two merge bases, a shallow clone and
a path that is not UTF-8 are refused.

A new head or base voids the evidence even if the diff is the same. A push has no patch: its commit is exact.

```bash
python3 tools/run_tests.py test_ci_patch
```

## Independent acceptance

`decide(..., acceptance=Verdict(verifier, decision, evidence, scope=…, requirement=…, current_commit=…, now=…))`
connects a verdict of #24. It accepts a receipt only if all of this holds, and denies otherwise:

- `Verifier.require_pass` succeeds now, so the verdict is current, not expired and not revoked.
- `now` is the decision's own `created_at`, and not before the verdict was made. Otherwise the reason is
  `verdict_checked_at_another_time`, because an expired verdict looks valid at an earlier time.
- The verdict has the scope that the caller named, and the repository and commit of the receipt.
- The receipt's canonical bytes are an artifact of evidence that satisfied the requirement the caller named.

The decision then names the verdict and that evidence in its `inputs`, so a later reader can find and check
them, and lists `verdict_expired` and `verdict_revoked` under `invalidated_by`. A pass by an acceptance of
another kind is marked `verdict_not_named`.

The producer of that evidence supplies `canonical(receipt)` as an artifact, so the reviewer and the verifier
judge the same bytes. Without `acceptance`, nothing is accepted.

**Nothing can pass today.** No reviewer is appointed (#6), and `src/reviewer/domains.json` maps only the paths
of FZKML/model, so the register refuses a review of a Core or OS commit with `unmapped_repository`.

[REVIEW.md](REVIEW.md) lists the claims for an independent reviewer. [REPORT.md](REPORT.md) makes one report over many runs. [CONTROLS.md](CONTROLS.md) says which code belongs to each of
the twelve controls of #27, and what each still needs.

## Replay

```bash
python3 tools/run_tests.py test_ci_receipt
```

```bash
PYTHONPATH=src:. python3 -m ci_collector FZKML/fzkml 51511689797 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

| Run | Result on 2026-12-24 |
|---|---|
| Core 51511689797 | Push, 1 attempt, 5 of 5 jobs succeeded, 0 artifacts. Collection `COMPLETE`, outcome `NO_DECISION`: required checks at run time unknown, no independent acceptance |
| OS 51461571494 | Push to main at `44a322f956139b5df3884e0f11c539305d2ccea2`, 1 attempt. 14 of 15 jobs succeeded, `fixtures / hosted-baseline` was skipped, 6 artifacts. Collection `COMPLETE`, outcome `NO_DECISION` for the same two reasons |

**Why `hosted-baseline` was skipped:** the run was a push. `os-fixtures.yml` runs that job only on
`schedule`, or on `workflow_dispatch` with `hosted_baseline` set, and `tools/ci/classify.py` lists it as a
job that may skip. So it is a conditional skip, not a missing result. It is also not a pass: this run says
nothing about the hosted baseline.

The same command takes `FZKML/fzkml-os 51461571494 44a322f956139b5df3884e0f11c539305d2ccea2`.

## Limits

- GitHub's metadata has no patch digest, so the receipt has none. The caller computes it from a clone, and the
  collector cannot check that the clone is the repository it is said to be. Commit ids limit what can be wrong.
- A pull request run tests a merge commit that the metadata does not name. Base, head and patch fix its inputs.
- Expected artifact digests are compared with what GitHub reports, not with the bytes.
- A receipt repeats GitHub's statements. It does not show that a job did what its name says.
- GitHub shows a skipped lane once, under its caller's name, and lists every called workflow, skipped lanes
  included. Seen on live OS pull request runs 51591183995 and 51589950685. If that changes, OS runs end in
  `contract_unknown`, not in a false pass.
- A journal keeps the first receipt of an attempt. When a retry is added, the new receipt refers to its
  predecessors by attempt number and by the digest of the later collection.
- A pull request that edits its own workflow, or whose base has since changed that file, stays undecided:
  the metadata does not show which version ran.
- An incomplete receipt is not journaled, so a failed attempt with an expired artifact must be collected
  before the artifact expires.
- Policy history needs someone to take snapshots regularly. Nothing does yet.
