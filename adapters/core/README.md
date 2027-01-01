# CI adapters for Core and OS (#25)

Turn one workflow attempt into a sanitized `ci_event.projection`. Core data is here, OS data is in
[`adapters/os/`](../os/README.md); both use `projection.py`. Schemas: `schemas/ci_event/`.

A projection never says that something is correct. `scientific_acceptance` can only be
`NOT_OBTAINED`, and the outcome is always `NO_DECISION`.

The sidecar reader applies the smaller of the contract's byte limit and the 64 KiB
adapter limit before parsing. Rejected telemetry leaves the source statuses intact.

## Four statuses that stay apart

| Field | Whose statement | Changes when the sidecar is missing or refused? |
|---|---|---|
| `workflow_status` | GitHub, about the attempt | No |
| `jobs` | GitHub, about each job, beside what the contract expected | No |
| `telemetry`, `results`, `platform` | The producer's sidecar: `ABSENT`, `ACCEPTED` or `REJECTED` | Yes, only these |
| `scientific_acceptance` | Nobody here | Constant |

## What is covered

`contracts.json` describes each workflow file by Git blob. If the bytes change, the contract is stale
and projection stops.

| Repository | Workflow | Jobs by family |
|---|---|---|
| Core | `cpu.yml` | `validate` test, `proof` proof, `conformance` numeric, `registry` governance, `required-cpu` aggregate |
| Core | `governance.yml` | `governance`, `dco` (pull requests only) |
| Core | `language.yml` | `integration` test, `weekly` proof, `declared-unavailable` |
| OS | `ci.yml` and the ten workflows it calls | classifier, build, boot, fixtures, dependency, unsafe, fuzz, image, kernel, reproduction, `ci-summary` |
| OS | `governance.yml`, `os-security.yml`, `unsafe-review.yml` | registry and DCO, scheduled fuzz and inventory, trusted unsafe review |

Three facts that a green check hides:

- `dco` runs only on pull requests, so it is skipped on a push.
- `declared-unavailable` is green when a proof profile is confirmed **not** to have run. A sidecar
  that reports it as `PASS` is refused.
- `fixtures / hosted-baseline` runs only on a schedule, or on a manual run that asks for it. On a push
  or pull request its skip is conditional. It is not a missing result, and not a pass.

## Required checks

Read on 2026-12-24. This can change at any time; #26 records it per run.

| Repository | Required | Source |
|---|---|---|
| Core | `governance`, `dco`, `required-cpu`, all from app 15368, strict, admins included | Live branch protection. Rulesets are empty |
| OS | `ci-summary` from app 15368, strict | Live ruleset 29436405. There is no branch protection |

Neither repository requires an approving review, so a merge shows no independent one.

## Refusals

| Code | Cause |
|---|---|
| `contract_mismatch`, `workflow_mismatch` | Another contract, or other workflow bytes |
| `wrong_repository` | The run belongs to another repository |
| `wrong_run` | A job or the sidecar names another repository, run, attempt or commit |
| `conflicting_result`, `duplicate_result` | One result id twice |
| `unknown_job`, `duplicate_job` | Not in the contract, or listed twice |
| `toolchain_mismatch`, `firmware_mismatch`, `platform_mismatch` | Not the platform the contract names |
| `secret_marker` | Text shaped like a credential. The error does not repeat it |
| `too_large` | Above 64 KiB |

## What the producers do not publish

Recommendations to the Core and OS owners. Nothing here changes their workflows.

[SIGNALS.md](SIGNALS.md) has the exact proposals, and what the files that CI already writes contain.

1. No workflow publishes a sidecar, so numeric, proof and test ids are unknown. `ci_event.sidecar` is a
   proposal.
2. The OS lane plan exists only inside a job. Without it, a lane skipped on a pull request cannot be told
   from one skipped by mistake. Publishing the plan as a check summary would settle it.
3. Firmware and milestones are only in logs and artifact bodies, which are not read.
4. A pull request run tests a merge commit that the metadata does not name.

## Replay

Needs read-only clones of both products at their main commits.

```bash
python3 tools/run_tests.py test_ci_event
```

```bash
PYTHONPATH=src:. python3 -m adapters.core ../fzkml ../fzkml-os
```

| Core | OS | Result |
|---|---|---|
| `43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf` | `44a322f956139b5df3884e0f11c539305d2ccea2` | 3 and 4 contracts, 0 stale files |
| `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` | `d08dab5e2708404483e1245f33223eed7237a7ba` | The same. No contract: 6 Core workflows and 1 of OS. 0 changed output formats |

## Limits

- Contracts were written by reading the workflows. They cover job conditions, not every step.
- Secret detection matches known shapes. It lowers the risk and proves nothing.
- OS job names of `ci.yml` match live run 51461571494. Those of the other three OS workflows were not
  compared with a run.
