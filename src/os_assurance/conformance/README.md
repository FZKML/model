# Hosted and native parity (#36)

Compares one native run with its hosted reference. Schemas: `schemas/native/`.

## What must be equal first

Any difference refuses the comparison with its own code.

| Bound | Code |
|---|---|
| Core commit | `upstream_mismatch` |
| Numeric contract, fixture | `numeric_contract_mismatch`, `fixture_mismatch` |
| Input digests, number types, shapes | `input_digest_mismatch` |
| Artifact, graph, operators | `artifact_mismatch`, `graph_mismatch`, `operators_changed` |
| Scale, zero point, rounding | `quantization_changed` |
| Memory and step limits | `limits_changed` |

Scales are integer fractions, so no floating-point value is ever compared.

Also refused: `unsupported_operator`, `unsupported_dtype`, `host_only_execution` (a probe on the build
host is a hosted result), `stub_as_kernel`, `machine_mismatch`, and `unmerged_as_merged` or
`unmerged_as_released` when a run's label is not backed by the caller's list of commits and releases.

## Result

`EQUAL`, `DIFFERENT` with the first mismatch, or `NOT_COMPARABLE` if a run ended in an error or ran out
of resources. A machine run that never reached the kernel, did not finish or had failed tests decides
nothing, nor does a board that is not measured or has no provenance. `gaps` stay in the record even on a pass, for example `no_board_evidence` and
`backend_kind_differs`. Equal results from two builds of one implementation are not an independent check.

## State today

| Input | State at OS `44a322f956139b5df3884e0f11c539305d2ccea2` and Core `43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf` |
|---|---|
| Portable verifier crate (Core PR 409) | Open, not merged. OS PR 204 uses it: `UNMERGED`, experimental |
| Verifier probe in the OS | Runs on the host only, so it is hosted evidence |
| Native inference (OS PRs 206, 213) | Not in main |
| Core release | None exists |

So **no native result can qualify today**, for the verifier or for inference.

## Boundary to #29

`NumericContract` has two questions: does this contract support an operator, and a number type? #29 is an
open pull request. It was read, not merged. It fits like this:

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
