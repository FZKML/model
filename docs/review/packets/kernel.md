# Review packet: kernel

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Does the kernel at this revision set up memory, stacks, interrupts and page tables as ADRs 0002 to 0009 require, and is the list of isolation controls complete for the parts that do not exist yet?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml-os | `d08dab5e2708404483e1245f33223eed7237a7ba` |

A review covers these commits only.

## Scope in this repository

- `schemas/isolation/`
- `schemas/native/`
- `src/domain_reasoning/`
- `src/os_assurance/`
- `src/os_assurance/conformance/`
- `src/os_assurance/isolation/`

## Expertise needed

Operating system kernels on x86-64: paging, privilege levels, interrupts, capability systems. Reading Rust and assembly.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| fzkml-os | `docs/adr/0006-memory.md` | memory rules |
| fzkml-os | `docs/adr/0007-capabilities.md` | invariants I1 to I10 |
| fzkml-os | `docs/adr/0008-process-and-ipc-abi.md` | processes and IPC |
| fzkml-os | `kernel/src/vm.rs` | address spaces |
| fzkml-os | `kernel/src/stack.rs` | guarded stacks |
| fzkml-os | `kernel/src/exceptions.rs` | exception entry |
| fzkml-os | `crates/fzkml-paging` | page table code |
| model | `src/os_assurance/isolation/controls.json` | the control list |
| model | `src/os_assurance/conformance/__init__.py` | what a native result has to show |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_isolation
python3 tools/run_tests.py test_native
# In an OS checkout, with the pinned QEMU:
cargo test --workspace
tools/ci/os-qemu.sh
```

## Accept only if

1. Every invariant of ADR 0007 has a control, or a stated reason why it cannot be observed.
2. The reviewer names controls that are missing, side channels included, or states that none are.
3. The kernel tests that stand for a control really exercise it.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- The kernel has no scheduler, processes, system calls, IPC or user space. Most controls are `UNKNOWN` for that reason.
- ADRs 0002 and 0006 to 0009 were accepted by the maintainer's own merge.
- `docs/adr/0005-testing-and-evidence.md` is still proposed.
- #102, merged after this commit, adds controls and exact cases. This packet does not cover it: ask for a request on a
  later commit to include it.
