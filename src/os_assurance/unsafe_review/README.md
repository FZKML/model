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

## What a reviewer has to settle

Each site carries prompts from its text: `aliasing`, `initialization`, `lifetime`, `alignment`,
`ordering`, `concurrency`, `interrupts`, `dma`, `caller`, `panic`, `abi`. They are questions, not
findings. An absent prompt does not mean the question is settled.

## OS at `44a322f956139b5df3884e0f11c539305d2ccea2`

| Measure | Value |
|---|---|
| Rust files, sites, unreadable files | 94, 185, 0 |
| Compiled for `x86_64-unknown-none` | 179 yes, 6 unknown |
| Same count per file and kind as the OS's own `unsafe-inventory.txt` | Yes, 185 of 185 |
| Functions without a safety comment of their own | 2, `kernel/src/heap.rs:247` and `:251`. The `unsafe impl` around them has one |

| Pull request | State in Git | Meaning |
|---|---|---|
| OS 150, 157 | In main | The trusted check exists on the base branch |
| OS 181 | **Not in main** | Proposes signing code that is already merged. Its own text says this is not independent review |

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

Expected: `inventory sha256:c59a9acf9aab713184ca14f489f26742d2ad0c419f171540bb14674e20fd236e`.

## Limits

- Lexical. Macros are not expanded, so sites that a macro, `include!` or build script brings in are
  missing. The macro definition, `include!` or build script is listed instead.
- Syntax it does not know is listed as `unsafe_other`. `debug_assertions` is always unknown, because a
  release build differs from what `rustc --print cfg` prints.
- Pull request states come from Git ancestry. GitHub's own state was not readable.
- `Reviewers` stands for #6, an open pull request with every role unfilled, `rust_unsafe` included. It
  also needs a path map for the OS, which the OS owners decide.
- The symbol index of #13 does not record unsafe sites, so this scanner is separate. Its sites could
  later point to those symbols.
