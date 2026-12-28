# Review packet: rust_unsafe

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Is each `unsafe` block, assembly routine and entry symbol in the OS sound under the conditions written beside it, and does the scanner find every one of them?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml-os | `d08dab5e2708404483e1245f33223eed7237a7ba` |

A review covers these commits only.

## Scope in this repository

- `schemas/unsafe/`
- `src/domain_reasoning/`
- `src/os_assurance/`
- `src/os_assurance/unsafe_review/`
- `src/semantic_overlay/`

## Expertise needed

Rust's memory model, inline and global assembly on x86-64, firmware calling conventions.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| fzkml-os | `docs/UNSAFE-POLICY.md` | rules |
| fzkml-os | `unsafe-inventory.txt` | the inventory |
| fzkml-os | `governance/unsafe-allowlist.toml` | crates that may use it |
| fzkml-os | `kernel/src/arch.rs` | entry and CPU tables |
| fzkml-os | `boot/uefi/src` | firmware calls and the jump to the kernel |
| model | `src/os_assurance/unsafe_review/scan.py` | second scanner |
| model | `src/os_assurance/unsafe_review/assess.py` | what counts as a review |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_unsafe
# In an OS checkout:
cargo run -p fzkml-unsafe-audit -- check
```

## Accept only if

1. Every site has a condition that is true at each caller, or a finding.
2. The reviewer adds an unsafe site by macro, `include!` and assembly, and the inventory changes each time.
3. The review names the head, base, target and cfg set that were read.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- `governance/allowed_signers` lists no key, so no signature on a review can be checked.
- A `SAFETY` comment shows that a reason was written, not that it is right.
- The scanner reads text. It does not expand macros.
