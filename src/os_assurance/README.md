# OS assurance (#33, #34, #35, #36)

What is known about FZKML OS, and how strongly. Read at
[`d08dab5e`](https://github.com/FZKML/fzkml-os/tree/d08dab5e2708404483e1245f33223eed7237a7ba),
2026-12-25, without building or booting it. This is one reading, not a review.

**In short:** the OS boots a small kernel in an emulator, runs its own checks and halts. It has no processes,
scheduler, system calls, drivers or services yet. Nothing has run on a physical board.

## Five kinds of statement

| Kind | Means | Does not mean |
|---|---|---|
| Decided | An ADR describes it | That code exists |
| Implemented | Code exists | That it was run |
| Hosted | Tested on an ordinary computer | Anything about the kernel at run time |
| Emulated | Seen in the pinned QEMU | Anything about a physical board |
| Physical | Seen on a named board at a recorded firmware version | Any other board |

## What exists

| Area | Where in the OS | State | Strongest evidence |
|---|---|---|---|
| UEFI loader | `boot/uefi` | Implemented | Emulated (OVMF) |
| BIOS loader | `boot/bios` | Implemented | Emulated (SeaBIOS) |
| Handover to the kernel, checked before use | `crates/fzkml-boot-info` | Implemented, ADR 0003 | Emulated, with three refused cases. Fuzzed on the host |
| Serial and screen console, panic report | `kernel/src/{serial,fb,diag}.rs` | Implemented | Emulated |
| Physical memory | `kernel/src/frames.rs`, `crates/fzkml-memory` | Implemented | Emulated |
| Kernel page tables, no page both writable and executable | `kernel/src/vm.rs`, `crates/fzkml-paging` | Implemented | Emulated |
| Kernel stacks with guard pages | `kernel/src/stack.rs` | Implemented | Emulated |
| Kernel heap | `kernel/src/heap.rs`, `crates/fzkml-allocator` | Implemented | Emulated |
| Exceptions, interrupts, clock | `kernel/src/{exceptions,irq,apic,clock}.rs` | Implemented | Emulated |
| Locks | `crates/fzkml-sync` | Implemented. One processor in use | Emulated and hosted |
| System call numbers | `crates/fzkml-abi` | Constants only. The kernel serves none | Hosted |
| Processes, scheduling, IPC, capabilities | ADRs 0007 and 0008 | **Decided only** | None |
| Device access from user space | ADR 0009, `drivers/` holds a README | **Decided only** | None |
| Services, storage, network | `services/` holds a README | **Planned only** | None |
| Native verifier | `docs/porting/verifier-matrix.md` | **Not ported.** Core does not build for the bare target | A small probe, on the host |
| Native inference | `services/README.md` | **Planned only** | None |

"Emulated" means that CI runs such a check. A record kept in Git exists only for kernel `7abffc7c`, which is
older than this commit, and nobody has signed it.

## From power-on to halt

1. The firmware starts the UEFI or the BIOS loader. One image carries both, and one kernel for both.
2. The loader prints the kernel's SHA-256, sets up first page tables and enters the kernel.
3. The kernel checks the handover, then builds frames, its own page tables, heap and guarded stacks.
4. It moves to a guarded stack and starts interrupts and the clock.
5. A test build runs the test named on the command line. Any other build prints a line and halts.

An initramfs is required, but nothing in it is started.

## Authority

ADR 0002 plans a microkernel: drivers and services in user space, each holding only the capabilities it was
given. Until that exists, everything runs in the kernel's own privilege level. Until an IOMMU is shown to
stop them, devices with DMA are trusted too.

## Link to Core

- One pin: `fixtures/pilot-a1/PIN` names Core `780e723e`, for verifier test vectors.
- The kernel uses no Core code. ADR 0001 keeps the products independent.
- Core's inputs are the same at `43bece7c`, but its envelope contract and code registry have changed.

## Build and CI

Rust 1.100.1. Kernel target `x86_64-unknown-none`, UEFI loader `x86_64-unknown-uefi`.

| Workflow | Shows | Kind |
|---|---|---|
| `ci`, `os-build`, `os-repro` | It builds, and builds the same twice | Hosted |
| `os-qemu`, `os-kernel`, `os-image` | Both boot paths and the kernel's own tests | Emulated |
| `os-fuzz` | Parsers under random input | Hosted |
| `os-unsafe`, `unsafe-review`, `unsafe-review-advisory` | Unsafe code is listed. A label or signature is asked for | Hosted |
| `os-deps`, `os-security`, `governance` | Dependencies, licences, repository rules | Hosted |

These are what the workflow files say. Whether each run was green was not looked up.

## Physical board

The maintainer reported a Supermicro X11SCL-IF as arrived on 2026-12-23. **Nothing has been measured on it.**
Its record says `pending` in every field except the board's name, so no evidence can refer to it yet.

## Modules here

| Module | Question it answers |
|---|---|
| [`unsafe_review`](unsafe_review/README.md) (#33) | Did a qualified person look at every unsafe site of this exact change? |
| [`boot`](boot/README.md) (#34) | How far did this kernel get, and on what kind of machine? |
| [`isolation`](isolation/README.md) (#35) | Which isolation controls were shown to hold, and by which cases? |
| [`conformance`](conformance/README.md) (#36) | Does a native result equal the hosted one, for the same inputs and rules? |

`acceptance.Verdict` connects all four to the verifier (#24). It accepts a record only if the verdict

- passes now, for the scope and requirement the caller names;
- has exactly this record among the artifacts of its evidence;
- is about the commit the record states, and the same kind of environment;
- was reviewed in the domains the record needs:

| Record | Review domains |
|---|---|
| `machine.evidence` | `hardware` |
| `isolation.observation` | `kernel` |
| `native.run` | `arithmetic` and `kernel` |
| `unsafe.inventory` | `rust_unsafe` |

An observation or native run names no commit itself. The machine record it came from does, so the caller
supplies that record. Accepting an observation does not accept its machine record.

No reviewer is appointed, so nothing is accepted today.
