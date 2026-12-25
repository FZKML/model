# CI receipts (#26)

Records what GitHub's metadata says about each attempt of a run, then judges it. Schemas:
`schemas/ci_receipt/`. Only GET requests, on an allowlist of metadata paths. Logs, artifact bodies,
re-runs and dispatches are refused with `endpoint_not_allowed`.

| Record | Says | Never says |
|---|---|---|
| `ci_receipt.receipt` | What was visible for one attempt, and whether the collection was complete | Whether it is good |
| `ci_receipt.decision` | `PASS`, `FAIL` or `NO_DECISION` for that attempt, with reasons | Anything about cryptography, privacy, isolation or hardware |

## Decision

Checked from the top.

| Situation | Outcome |
|---|---|
| Collection `CONTRADICTORY` | `NO_DECISION` |
| A job or required check failed. More metadata cannot undo it | `FAIL` |
| Collection `INCOMPLETE`, or the run itself did not succeed | `NO_DECISION` |
| Workflow bytes, head freshness or required checks at run time unknown | `NO_DECISION` |
| A newer attempt or commit exists, or the pull request's base moved or is not supplied | `NO_DECISION` |
| The same required check has a later result on this commit that is not a success | `NO_DECISION` |
| An expected artifact is missing, ambiguous or has another digest | `NO_DECISION` |
| Everything ran as expected, but no independent acceptance | `NO_DECISION` |
| The same, independently accepted | `PASS` |

A green retry keeps its failure: `earlier_failures` lists it and the reasons include
`earlier_attempt_failed`. The verifier in #24 is stricter and leaves differing attempts unresolved.
Its answer wins, because `PASS` needs its acceptance.

A skipped optional job is `AS_EXPECTED`. It never satisfies a required check.

## What can be seen

| Field | Source | If missing |
|---|---|---|
| Repository, workflow, run and attempt ids, event, actor type | Run, each attempt | Refused |
| Commit, tree, workflow and called-workflow blobs | Run, contents | `INCOMPLETE` |
| Jobs, steps, runner labels, checks and their app | Every page, counted against the total | `INCOMPLETE` |
| Pull request base and head | Run. Shown as they are now. Empty for forks and closed pull requests | `NO_DECISION`, also if the head is not the commit that ran |
| Artifact names, digests, expiry | Artifact list | Expired gives `NO_DECISION` |
| Required checks **now** | Branch protection and rulesets, read separately | Unknown, never "none". Only GitHub's explicit "Branch not protected" counts as none |
| Required checks **then** | Only from equal snapshots before the start and after the end | `policy_at_run` unknown |
| Lane plan, merge commit, SBOM and attestation contents | Not in metadata | Listed under `unavailable` |

## Interface for #27

Everything is offline through `Transport.get(path, params) -> Response`.

- `tests/gen/ci_receipt.py`: `World`, a synthetic GitHub. Change its data to break something.
- `collect(transport, repository, run_id, observed_at=…, snapshots=…, refuse=…)`: one receipt per attempt.
- `decide(receipt, created_at=…, contract=…, current_head=…, current_base=…, expected_artifacts=…, lanes=…, other_contracts=…, acceptance=…)`.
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

## Independent acceptance

`decide(..., acceptance=Verdict(verifier, decision, evidence, scope=…, requirement=…, current_commit=…, now=…))`
connects a verdict of #24. It accepts a receipt only if all of this holds, and denies otherwise:

- `Verifier.require_pass` succeeds now, so the verdict is current, not expired and not revoked.
- The verdict has the scope that the caller named, and the repository and commit of the receipt.
- The receipt's canonical bytes are an artifact of evidence that satisfied the requirement the caller named.

The producer of that evidence supplies `canonical(receipt)` as an artifact, so the reviewer and the verifier
judge the same bytes. Without `acceptance`, nothing is accepted.

**Nothing can pass today.** No reviewer is appointed (#6), and `src/reviewer/domains.json` maps only the paths
of FZKML/model, so the register refuses a review of a Core or OS commit with `unmapped_repository`.

[REPORT.md](REPORT.md) makes one report over many runs. [CONTROLS.md](CONTROLS.md) says how far each of the twelve
controls of #27 has come.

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

- No patch digest is recorded, because the metadata has none. Base and head commits fix the patch.
- Expected artifact digests are compared with what GitHub reports, not with the bytes.
- A receipt repeats GitHub's statements. It does not show that a job did what its name says.
- GitHub shows a skipped lane once, under its caller's name, and lists every called workflow, skipped lanes
  included. Seen on live OS pull request runs 51591183995 and 51589950685. If that changes, OS runs end in
  `contract_unknown`, not in a false pass.
- A journal keeps the first receipt of an attempt. When a retry is added, the new receipt refers to its
  predecessors by attempt number and by the digest of the later collection.
- Policy history needs someone to take snapshots regularly. Nothing does yet.
