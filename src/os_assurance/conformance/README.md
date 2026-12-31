# Hosted and native parity (#36)

Compares one native run with its hosted reference. Schemas: `schemas/native/`.

## What must be equal first

Any difference refuses the comparison with its own code.

| Bound | Code |
|---|---|
| Core commit | `upstream_mismatch` |
| Numeric contract, fixture | `numeric_contract_mismatch`, `fixture_mismatch` |
| Input digests, number types, shapes | `input_digest_mismatch` |
| Input encoding, by the digest of its specification | `encoding_mismatch` |
| Registry that gives error codes their meaning | `code_registry_mismatch` |
| Artifact, graph, operators | `artifact_mismatch`, `graph_mismatch`, `operators_changed` |
| Scale, zero point, rounding | `quantization_changed` |
| Memory and step limits | `limits_changed` |

Scales are integer fractions, so no floating-point value is ever compared.

Also refused: `unsupported_operator`, `unsupported_dtype`, `host_only_execution` (a probe on the build
host is a hosted result), `stub_as_kernel`, `machine_mismatch`, and `unmerged_as_merged` or
`unmerged_as_released` when a run's label is not backed by the caller's list of commits and releases.

## Result of one pair

`EQUAL`, `DIFFERENT` with the first mismatch, or `NOT_COMPARABLE` if a run ended in an error, ran out of
resources, or only one side has the operation. Two sides that both refuse the same operation are equal.

- A machine run that never reached the kernel, did not finish or had failed tests decides nothing. Nor does
  a board that is not measured or has no provenance. These cases are `NOT_COMPARABLE`, as are negative
  tests or explicitly unclean builds. A different reported output in such a run stays unclassified.
- `gaps` stay in the record even on a pass, for example `no_board_evidence`, `backend_kind_differs` and
  `resources_measured_differently`.
- Equal results from two builds of one implementation are not an independent check.
- Format 1.0.0 did not name the encoding, so such a run decides nothing (`encoding_not_stated`).

In format 1.1.0 an `ERROR` needs a code (`unclassified_error`), a code needs its registry
(`code_without_registry`), a missing operation has to be named, and a resource figure needs its method.

## A whole plan

`plan` fixes, before anything runs: Core commit, encoding, code registry, limits, exact inputs of every case,
the expected answer, and how many boots have to repeat it. It needs cases that must be refused as well as
cases that must work. `conformance` goes through it:

| State of a case | Meaning |
|---|---|
| `MISSING` | No native or no hosted run. A plan with a missing case never passes |
| `REFERENCE_WRONG` | The hosted run does not give the planned answer, so there is nothing to compare with |
| `DIFFERENT` | Wrong answer: `accepted_what_must_be_refused`, `refused_what_must_be_accepted`, `wrong_error_code`, `results_differ` |
| `UNSTABLE` | Native runs disagree with each other |
| `UNFINISHED` | A run crashed or ran out of resources. A crash on bad input is not a refusal |
| `UNSUPPORTED` | The native side lacks an operation the plan needs |
| `INCOMPLETE` | Equal so far, but too few boots, or a gap from above |
| `EQUAL` | Reproduced, and accepted by someone else |

Runs of another kernel, machine, backend, encoding or limit are left out, with the reason.

## Test plan for the native verifier

`verifier_plan` builds the plan from Core's own `pilot-a1` vectors, and checks every file against Core's
manifest. At Core `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` it has 7 cases: one to accept, six to refuse.
The inputs are the same as at `780e723e`, the commit fzkml-os pins. The envelope contract and the code
registry have changed since, so results from the two commits are not comparable.

**The vectors do not test the proof.** All six refusals come from checks that run before it. A verifier that
skipped the credential, signature and proof checks would pass every case. The plan says so in `limitations`.
These codes on the envelope path have no case either:

| Code | What is needed |
|---|---|
| `envelope-context-mismatch` | An envelope for another context with the right parent |
| `envelope-encoding` | Not JSON; a missing, extra or mistyped field |
| `envelope-oversized` | 65,537 bytes. Core's test makes this file while it runs, so there are no bytes to pin |
| `revoked-proof-key` | A registry with a revoked key |
| Codes of `validate_contribution` | A changed proof, signature, credential and public input, one at a time |

New vectors have to come from Core. This module does not make any.

A native run then needs: `verifyd` in user space, a kernel whose digest is known, a machine record per boot (#34),
the planned number of boots, and the hosted run of the same cases at the same commit.

## Earlier evidence baseline

| Input | State at OS `d08dab5e2708404483e1245f33223eed7237a7ba` and Core `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` |
|---|---|
| Portable verifier crate | Not in Core main |
| Verifier in the OS | Not ported. `services/` holds a README. The probe in `tools/porting` runs on the host only, so it is hosted evidence |
| Native inference | Not in OS main |
| Hosted baseline | Core's test at `780e723e`, kept by the OS: 10 passed. It is not a `native.run` |

At those pins, native verifier and inference results remain `MISSING`.

## Native runtime source inventory

`os_assurance.conformance.inventory.runtime_inventory` seals a source snapshot
given an OS commit and a `read(path)` callable bound to that commit. It records
the digest of each supplied source file, the declared compiler channel and
targets from `rust-toolchain.toml`, and the declared kernel feature names from
`kernel/Cargo.toml`. Compiler binaries, enabled features and numerical results
need separate execution evidence. A missing source path remains `UNRESOLVED`.

On the current OS main pin `cf529ba4f9c3a0a245903584c3d9241c66344af0`, Rust
`1.100.1` declares `x86_64-unknown-none` and `x86_64-unknown-uefi`. The kernel
manifest declares `qemu-test` and `deterministic-entropy`. The tree includes the
kernel, process and scheduling code, capability and IPC code, device mapping
and user runtime. `tools/porting/verifier-probe` gives a verifier reference path.
The named native service manifests `services/verifyd/Cargo.toml` and
`services/model-runtime/Cargo.toml` are absent at that pin. The native model
runtime PR merged into a development branch. [Pinned OS tree](https://github.com/FZKML/fzkml-os/tree/cf529ba4f9c3a0a245903584c3d9241c66344af0) · [Native model runtime PR](https://github.com/FZKML/fzkml-os/pull/213)

The inventory is `NO_DECISION` with independent acceptance `NOT_OBTAINED`.
For later qualification, attach the actual compiler and feature manifest, the
exact hosted/native input and numeric contract, and classified boot records for
the selected environment. Physical use requires its own measured-board evidence.

```bash
python3 tools/run_tests.py test_os_runtime_inventory test_native
```

## Boundary to #29

`NumericContract` has two questions: does this contract support an operator, and a number type? #29 is merged.
It fits like this:

| Here | There |
|---|---|
| `numeric_contract` | `contract.digest` of a `conformance.suite` |
| `half_even`, `half_away`, `floor` | `nearest_ties_even`, `nearest_ties_away`, `floor` |
| Operators, tensor number types | **Nothing yet.** It covers `fzknum` rounding, evaluation and encoding |

Until it names operators, the default supports none and every comparison is `NO_DECISION` with
`numeric_contract_unavailable`. Its owner decides how operators are added.

## Replay

```bash
python3 tools/run_tests.py test_native
```

## Limits

- All runs here are synthetic. No kernel, proof or model was executed.
- A digest comparison finds the first different output, not the reason.
