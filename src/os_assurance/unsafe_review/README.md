# Unsafe code (#33)

Lists unsafe and assembly sites at one exact commit and target, and keeps apart five facts that are easy
to mix up. Schemas: `schemas/unsafe/`. It reads Git objects. It never builds or runs product code.

## Review matrix

| Fact | Shows | Does not show |
|---|---|---|
| `inventory_complete` | Every Rust file could be read | That anyone looked at a site |
| `label` | Someone set a label | Who, or what they read |
| `maintainer_signature` | A listed maintainer signed this exact change | Independence |
| `trusted_workflow` | The base branch's own check was green for this head | A review |
| `independent_review` | Someone verified, qualified and not the author covered every site | That the code is sound |

Only the last one, together with an accepted inventory, leads to `PASS`. With today's defaults nobody is
verified, so every assessment is `NO_DECISION`.

A review does not count if its head, base, target, cfg set or diff differ (`stale_head`, `stale_base`,
`wrong_target`, `wrong_diff`), if it names sites outside the change, if the reviewer is an author, or if
the identity is unverified. The authors come from the caller, never from the review, and the envelope has
to be the reviewer's own. Removed sites need review too.

An independent review also names the build it looked at (`wrong_configuration`) and the questions it settled.
A site is covered once every question it raises was in the scope of a review that counts
(`review_scope_partial`). Reviews in format 1.0.0 say neither, so they no longer count (`scope_not_named`).
A rejection counts in either format.

The context must agree with the inventory on repository, commit, tree and
target. A scoped approval of a context with unresolved build inputs remains
incomplete. An otherwise current rejection remains evidence against the change.

`Appointed` takes identity and eligibility from the register of #6: a signed statement, a current
appointment for `rust_unsafe`, no conflict, and another controller than every author.

## When an earlier review lapses

The OS policy says that a later change to safe code that an unsafe site relies on does not void a
sign-off. `standing` shows when that happened. It compares the reviewed build with the current one, site
by site, and never approves anything.

| Changed | Lapses |
|---|---|
| The site, or a file it pastes in with `include_str!` | That site |
| The same file, another Rust file of the package, its manifest, build script, linker script or assembly | Every site of the package |
| A local package it is built with, directly or not, or the features of either | Every site of the package |
| Target, `cfg`, profile, outside flags, lock file, toolchain, Cargo config, workspace manifest | Every site |
| Anything unresolved: a link, a broken manifest, features nobody stated | Every site (`context_incomplete`) |

Two packages that do not depend on each other do not affect each other. This lapses too much rather than
too little: a new comment in the same package is enough.

## What a reviewer has to settle

Each site carries prompts from its text: `aliasing`, `initialization`, `lifetime`, `alignment`,
`ordering`, `concurrency`, `interrupts`, `dma`, `caller`, `panic`, `abi`. They are questions, not
findings. An absent prompt does not mean the question is settled.

| Rust topic | What the review should bind to the exact change |
|---|---|
| Ownership, lifetimes and aliasing | Owners of allocations and borrows, their validity intervals, initialization and alignment at each boundary |
| Unsafe blocks and implementations | The preconditions each caller must establish and the implementation's object, layout and cleanup invariants |
| FFI and assembly | Calling convention, layouts, unwind or abort behavior, register and memory assumptions in the selected build |
| `no_std` | Target, resolved features, `core` and `alloc` requirements, allocator and panic handling |
| Concurrency and interrupts | Synchronization and ordering guarantees, the interrupt context, and state on teardown or fault |

## OS at `44a322f956139b5df3884e0f11c539305d2ccea2`

| Measure | Value |
|---|---|
| Rust files, assembly files that sites paste in, sites, unreadable files | 94, 2, 185, 0 |
| Compiled for `x86_64-unknown-none` | 179 yes, 6 unknown |
| Same count per file and kind as the OS's own `unsafe-inventory.txt` | Yes, 185 of 185 |
| Functions without a safety comment of their own | 2, `kernel/src/heap.rs:247` and `:251`. The `unsafe impl` around them has one |

| Pull request | State on 2026-12-24 | Meaning |
|---|---|---|
| OS 150, 157 | Merged | The trusted check exists on the base branch |
| OS 181 | **Open, not merged** | Proposes signing code that is already merged. Its own text says this is not independent review |

**A fault this found in the scanner itself.** Until now an edit to `boot/bios/src/stage1.s` or `stage2.s`
was not an unsafe change here, because the Rust line that includes them stays the same. The OS's own
audit already covers those bytes.

From that commit to main at `d08dab5e2708404483e1245f33223eed7237a7ba` (2026-12-25) no site changed. Still, a review
of all 185 sites would have lapsed for 96, all in `kernel/`, because safe kernel code changed. The other
89 would stand. No such review exists.

At this commit `governance/allowed_signers` lists no key and the gate has `count_reviews = false`. So no
signature or review can count there yet, whatever colour the check has.

## Replay

```bash
python3 tools/run_tests.py test_unsafe
```

```bash
rustc +1.100.1 --print cfg --target x86_64-unknown-none > cfg.txt
```

```bash
PYTHONPATH=src python3 -m os_assurance.unsafe_review ../fzkml-os github.com/fzkml/fzkml-os \
  44a322f956139b5df3884e0f11c539305d2ccea2 x86_64-unknown-none cfg.txt
```

Expected: `inventory sha256:7b267bc60ea227b167cf962b34347b3702efa61fbc8ab2ecb7d61037df162df5`. Before
included files counted it was `sha256:c59a9acf9aab713184ca14f489f26742d2ad0c419f171540bb14674e20fd236e`.
`rustc` 1.97.0 prints the same `cfg.txt` for this target as 1.100.1.

What lapses between two commits:

```bash
PYTHONPATH=src python3 -m os_assurance.unsafe_review ../fzkml-os github.com/fzkml/fzkml-os \
  44a322f956139b5df3884e0f11c539305d2ccea2 x86_64-unknown-none cfg.txt \
  d08dab5e2708404483e1245f33223eed7237a7ba release fzkml-kernel= fzkml-boot-uefi= fzkml-boot-bios=
```

Expected: `89 of 185 sites unaffected`.

## Limits

- Lexical. Macros are not expanded, so sites that a macro, `include!` or build script brings in are
  missing. The macro definition, `include!` or build script is listed instead.
- Syntax it does not know is listed as `unsafe_other`. `debug_assertions` is always unknown, because a
  release build differs from what `rustc --print cfg` prints.
- Every role of #6 is unfilled, `rust_unsafe` included, so `Appointed` accepts nobody today.
- Profile, features and outside flags are what the caller states. Someone has to check them against the
  build log.
- Registry packages are covered by the lock file only. Which code of a dependency a site relies on is not
  worked out.
- The symbol index of #13 does not record unsafe sites, so this scanner is separate. Its sites could
  later point to those symbols.
