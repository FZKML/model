# Compiler metadata over the static index (#169)

Answers: **which method, which generated item, which `cfg` alternative, for one exact build?**

The static index of #13 reads source text. It cannot see through macros, cannot tell which type a method
call is on, and does not know the target. A compiler can. This module joins *sanitized metadata* (names,
places and digests, never source text or messages) to the static index and returns an ordinary
`repo_index.Index`.

**No compiler runs here, and the format admits synthetic metadata only.**

```python
overlay, reasons = choose(index, records, Expected(toolchain, target), source=source)
index = overlay.index if overlay else index   # `reasons` says why there is no overlay
```

## What it is bound to

Repository, commit, tree, `Cargo.lock` blob, compiler release and commit, target, standard library,
features, `cfg`, whether tests were compiled, and the output digest of each tool. The caller says which
toolchain and target it means. A difference in any of them refuses the metadata as a whole:

| Code | Cause |
|---|---|
| `repository_mismatch`, `stale_overlay` | Another repository, or another commit |
| `lockfile_mismatch`, `selection_mismatch`, `toolchain_mismatch`, `target_mismatch` | Another build |
| `lockfile_selection_required` | The tree has several lockfiles and the caller supplied no exact path and blob |
| `incomplete_metadata` | A tool is missing, stopped or failed. Half a list looks like a whole one |
| `source_mismatch` | An invalid blob or span, or a reference place outside the item reporting it |
| `generated_without_origin` | A generated item that names no cause |
| `foreign_package`, `duplicate_package`, `duplicate_item` | A record speaks for a package that is not its own, or twice |
| `dependency_conflict` | A crate, version or source that the lock file does not name |
| `standard_library_conflict` | `std` on a target that has only `core` or `alloc` |
| `dangling_item`, `contradictory_reference` | The record contradicts itself |

Each metadata shard may report references or dependencies for its own packages. Cross-package
reference targets can still link. When several `Cargo.lock` files are present, set
`Expected.lockfile` to the chosen `(path, blob)`; every shard and every dependency must use it.
Passing `source` binds line bounds to rehashed bytes from the indexed revision. Older callers can
still join with index-level blob and symbol checks. Their `source_spans_verified` flag is false.

## What joining does

- **An item in the source** is matched by blob, lines, kind and name. No match, or several, is a gap.
- **A generated item** gets the key `…#generated:NAME`. Its citation is the macro call, derive or script
  line that caused it, with `generated` saying so. It never claims lines of its own.
- **A use** becomes `resolved` or stays `ambiguous`, such as a method on a trait object. A call to an
  implementation also reaches the trait's declaration. When a use carries a source location, it must
  be in the originating item's file and, for joined items, within its definition or generated cause.
- **A guess by name is dropped** only if the compiler listed every use in that item, resolved all that
  could be meant, and named another target. Otherwise it stays. `refuted` lists what was dropped.
- **An alternative the static index could not decide** is `active` if it was compiled, and `inactive` if it
  has a condition and was not. If the two disagree about anything else, that is a gap.
- **Resolved edges of the static index are never removed.**

`Overlay.reference_evidence(source_key, target_key)` reports the static and joined confidence
alongside the exact metadata receipts and their direct reference status. Inferred relations, such
as a macro origin edge, can be resolved in the joined index without a direct compiler observation.

The joined index names the metadata digest in its `extractor` field. So it cannot be mistaken for the static
one, and `compare`, `stale_keys` and `dependents` work as usual. New metadata for a new commit makes
the changed, generated and dependent items stale. Do not put both indexes under one scope of an `IndexSet`.

## Measurement

```bash
PYTHONPATH=src python3 -m semantic_overlay 1 40
```

Invented modules with traits, two types that share a method name, a method of another crate, macros, `cfg`
by feature and target, FFI and generated tests. 40 modules contain 680 uses. One run:

| 40 modules | Right | Wrong | Missed | Generated tests found |
|---|---|---|---|---|
| Static index, all edges | 440 | 25,360 | 240 | 0 of 80 |
| Static index, `resolved` only | 160 | 0 | 520 | |
| With metadata, all edges | 680 | 0 | 0 | 80 |
| With metadata, `resolved` only | 600 | 0 | 80 | |
| With metadata where every 4th use is unknown, all edges | 650 | 11,080 | 30 | 80 |
| The same, `resolved` only | 520 | 0 | 160 | |

Joining took 0.8 s, on top of 0.1 s for the static index. The wrong edges come from guessing by method name:
every module uses the name `area`, which is a hard case on purpose.

**These numbers do not predict real quality.** Metadata and truth come from the same generator, so they show
that the join loses and invents nothing. How complete a real compiler's output is stays unmeasured.

## Limits

- The 80 uses that are never `resolved` are calls on a trait object. That is the right answer.
- Uses written inside a macro body are not scored. The static index lists them for the macro.
- It is one build at a time. Nothing is said about other features, targets or toolchains.
- A finished build is no proof, no test result and no review of unsafe code.
- Metadata for a bare target says how names resolve there. It says nothing about how the target behaves.
- A record holds at most 1 MiB, so a large workspace needs one record per package.
- The names in the metadata are data. Nothing here acts on them.
- How real metadata could be produced one day is in [worker-protocol.md](worker-protocol.md).
