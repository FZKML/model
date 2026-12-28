# Review packet: arithmetic

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Do the conformance suite and the native comparison describe the numeric contract `fzknum-1.0.0` correctly, and would they catch an implementation that rounds, encodes or bounds a value wrongly?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml | `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` |

A review covers these commits only.

## Scope in this repository

- `benchmarks/conformance/`
- `schemas/native/`
- `src/domain_reasoning/`
- `src/os_assurance/conformance/`

## Expertise needed

Fixed-point and finite-field arithmetic: ties-to-even division of negative numbers, range proofs, canonical encodings. Reading Rust and Python.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| fzkml | `specs/NUMERIC-CONTRACT.md` | the contract |
| fzkml | `specs/numeric-contract-v1.json` | normative formulas |
| fzkml | `crates/fzkml-core/tests/numeric_vectors.rs` | Core's published vectors |
| model | `benchmarks/conformance/reading.py` | second reading of the contract |
| model | `benchmarks/conformance/suite.py` | mandatory cases, each with its reason |
| model | `src/os_assurance/conformance/__init__.py` | comparison of native and hosted results |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_conformance
python3 tools/run_tests.py test_native
```

## Accept only if

1. Every mandatory rounding, sign, range and encoding case is worked out by hand and agrees.
2. At least one wrong implementation of the reviewer's own is refused.
3. The tolerance rules admit no difference in a value that a proof commits to.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- `reading.py` and the hand cases have one author, so agreement between them proves little.
- Only `fzknum` is covered. `m0-relation` rounds ties up, which is a different contract.
- No native verifier exists, so nothing has been compared for real.
