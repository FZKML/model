# What product CI writes, and what is missing (#25)

The output reader compares any producer repository with the trusted run's
`repository.full_name` when supplied. A caller that has resolved a specific job
can also pass `job=` to require that match. Missing requested provenance makes the
binding partial and a disagreement raises `wrong_run`. Neither value is copied
from the caller into the producer's output.

## Pinned workflow and producer compatibility

The public Git tree at Core `be58dabcccb14a24127929b767bc0741550e29b1`
matches the three registered workflow contracts and the four output-reader source
pins. Six workflow files are outside those contracts.

At OS `cf529ba4f9c3a0a245903584c3d9241c66344af0`, the blobs for
`os-fuzz.yml` and `os-security.yml` differ from their registered workflow pins.
`schemas/evidence-v1.json` and `tools/matrix/test_matrix.py` also differ from the
output-reader source pins. `unsafe-review-advisory.yml` remains outside the
registered contracts. Revalidate the affected semantics before advancing the
pins. These observations compare public Git tree metadata. The replay uses
invented outputs and no product workflow or artifact executed.

Read at Core `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` and OS `d08dab5e2708404483e1245f33223eed7237a7ba`. The proposals are
for the owners of those repositories. Nothing here changes a workflow, a permission or a required check.

## Files that exist

`read_output(format, bytes, run=…)` in `outputs.py` (Core) and `../os/outputs.py` (OS) turns one file into a
`ci_event.output` record: tested commit, assertions, file digests, states, and a list of what is `missing`. It
downloads nothing. A file that names another run is refused with `wrong_run`. What a file leaves out is never
filled in from the run.

| Format | Written by | Kept by CI? | Assertion ids | Missing |
|---|---|---|---|---|
| `fzkml/evidence-gates-1.0.0` | `scripts/ci-evidence`, required job `validate` | **No.** It stays in `$RUNNER_TEMP` | 32 gates | Job, runner image, reproduction |
| `fzkml/ci-run-1.0.0` | `scripts/research`, `journal.json` | 7 days | Repetition number | Job, clean tree, runner image, reproduction, files |
| `fzkml/research-outcome-1` | `scripts/research classify-artifacts` | 7 days | None. The repetitions lose their numbers | As above |
| `fzkml-os/evidence-1` | `fzkml-qemu`, one record per boot | 14 days, and 7 committed | Boot and test names | **Run id, attempt**, job. The runner image is set in CI and null in the committed records |
| `fzkml-os/ci-diagnostics` | `tools/ci/ci-diag.sh`, `manifest.json` | 14 days, 4 lanes | None | Tool versions are free text in another file |
| `fzkml-os/test-matrix-result` | `tools/ci/test-matrix.sh`, `result.json` | 14 days | The lane | Run id, attempt, commit |

Every format also lacks the **toolchain**, the **workflow blob** and, on pull requests, the **head commit**.
`GITHUB_SHA` is then a merge commit. That is useful too: it is the only place that names what was really tested.

Two facts that a green check hides:

- The OS test matrix is green with the result `zero-evidence`: 7 kernel records exist, and they fill 0 of 66 cells.
- All cargo and Python unit test names exist in logs only.

## Proposed signals

### 1. Keep the evidence gates (Core, `cpu.yml`, job `validate`)

The best record that exists is thrown away. After the step that runs `scripts/ci-evidence`:

```yaml
- name: Keep the evidence gate record
  if: always() && steps.gates.outcome == 'success'   # give the ci-evidence step `id: gates`
  uses: actions/upload-artifact@<the commit pinned in language.yml>
  with:
    name: evidence-gates-${{ github.run_attempt }}
    path: ${{ runner.temp }}/fzkml-ci-evidence/evidence.json
    retention-days: 14
    if-no-files-found: error
```

**Done when** `read_output("fzkml/evidence-gates-1.0.0", …, run=…)` returns binding `EXACT` on a push.

### 2. One identity block (both)

Add this object, under the key `ci`, to every record above. All values exist in the job already.

| Field | Source |
|---|---|
| `repository`, `run_id`, `attempt`, `job` | `GITHUB_REPOSITORY`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`, `GITHUB_JOB` |
| `tested_commit` | `git rev-parse HEAD` |
| `head_commit` | `github.event.pull_request.head.sha`, or `github.sha` when it is empty, passed in as an environment variable |
| `workflow_path`, `workflow_blob` | The file that defines the job, and `git rev-parse HEAD:<path>` |
| `toolchain` | `release` and `commit-hash` of `rustc -vV` |
| `runner_image` | `ImageOS` and `ImageVersion`, joined with `-` |

`evidence-v1.json` and `ci-run-1.0.0.json` are closed schemas, so each needs a new minor version.
**Done when** `missing` no longer lists these fields, and a file from another attempt is refused with `wrong_run`.

### 3. Lane plan (OS, `ci.yml`, job `classify`)

Write what `classify.py` decided to `lane-plan.json` and keep it:

```json
{"schema_version": "1.0.0", "base": "<commit>", "head": "<commit>", "classifier_blob": "<blob>",
 "lanes": {"kernel": true, "fuzz": false}, "reason": {"fuzz": "no matching path"}}
```

**Done when** `project(…, lanes=plan["lanes"])` gives no `UNKNOWN` job on a pull request.

### 4. Test results with stable ids (both)

One line for each test, in `results.jsonl`: `{"id": "<crate or module>::<test path>", "outcome": "pass|fail|ignored"}`.
An id never contains a number that depends on order, a duration, a path of the machine or a message. Python's
`unittest` can write it from a result class. For cargo, `cargo test -- --list` gives the names and the plain output
the results. The JSON output of `libtest` is unstable, and a new test runner is a dependency decision for the owners.
**Done when** two runs of one commit give the same ids, and a deleted test shows up as a missing id.

### 5. Reproduction id (both)

The digest of the exact command line as a JSON list, the lock files and the fixture digests. `evidence-1` holds the
command, but with paths such as `/home/user/…`, so the digest differs on each machine. Replace the checkout and output
folders with `$SRC` and `$OUT` first.
**Done when** the same case on two machines has the same id.

### 6. Artifact references (both)

`actions/upload-artifact` returns `artifact-id` and `artifact-digest`. `reports.yml` in Core already prints them. Write
them into the summary record of each lane, so that a verdict can name exact bytes after the artifact expires.
**Done when** the digest equals the one GitHub's artifact list reports.

### 7. Tool versions as data (OS, `ci-diag.sh versions`)

Write `tool-versions.json` beside the text: `rustc`, `qemu`, and the package version and SHA-256 of `ovmf` and `seabios`.

## Workflows without a contract

A run of one of these always ends in `contract_unknown`. None is a required check.

| Repository | Workflow | Note |
|---|---|---|
| Core | `codeql.yml`, `gpu.yml` | Outside service, and disabled |
| Core | `research.yml`, `research-reconcile.yml`, `reports.yml` | Scheduled, or gated on approval |
| Core | `release.yml` | Runs on a tag only. No tag exists, so it has never run |
| OS | `unsafe-review-advisory.yml` | Reports only |

## Check

```bash
python3 tools/run_tests.py test_ci_output
```

```bash
PYTHONPATH=src:. python3 -m adapters.core ../fzkml ../fzkml-os
```

The second command also reports product files whose bytes changed since a reader was written.

**Tried on real output:** the 7 committed OS boot records and the example, and files that the products' own code wrote
in a container, not in CI, at the two commits above: gates, journal, outcome, diagnostics manifest and matrix result. No
artifact of a real CI run was read.
