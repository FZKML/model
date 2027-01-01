# Repository index (#13)

A static index of one commit, bound to repository, commit, tree and blob ids. It reads Git objects.
It never checks out, builds, imports or runs product code.

```bash
PYTHONPATH=src python3 -m repo_index find --repo github.com/fzkml/fzkml --git ../fzkml \
  --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf evaluate_batch
```

Four more questions it answers:

| Command | Answer |
|---|---|
| `impact --since OLD --commit NEW [NAME]` | What changed, which components, tests, documents and workflows refer to it, and through which chain |
| `drift --commit NEW [--since OLD]` | Documents naming untracked paths, and unchanged text that names changed or removed code |
| `history --commit NEW NAME` | One symbol through the first-parent commits: added, changed, renamed, moved, deleted |
| `find NAME` | Definition, the tests that reach it, and those with an assertion about it (`asserted_in`) |

Each chain in `impact` is made of edges in one of the two indexes, and is only as good as its worst
step: `resolved`, `ambiguous` or `name-only`.

`find NAME --rust-context` and `Index.rust_context(key)` add the declared visibility, enclosing
module declarations, Cargo target, inferred features, `cfg`, test marker, and source-declared
`no_std` state. Dependencies retain their static confidence and exact target citations. Visibility
describes the lexical module path. Re-exports can expose another path, and conditional `no_std`
attributes still need a compiler to confirm the build outcome. Context comes from a fresh `build` or
`refresh` and is bound to the returned citation's complete index digest. The serialized index format
is unchanged. An index loaded from that document alone can still serve the original queries. A
compiler overlay uses its own reference evidence API for joined relationships.

`find NAME --relationships` adds direct incoming and outgoing edges for every matching symbol,
with repository, commit, blob and line citations at both ends. The report retains ambiguous and
name-only edges and their confidence. Static references include paths used in calls, signatures and
other expressions. Use a compiler overlay when a question requires compiler evidence about a call.

## Keeping facts between runs

Off unless you ask for it. Naming a file is what allows the storage:

```bash
python3 -m repo_index build … --cache facts.db --cache-access my-team
python3 -m repo_index cache size facts.db
python3 -m repo_index cache withdraw facts.db --repo example.invalid/a/b --blob OID   # or the whole repository
python3 -m repo_index cache clear facts.db
```

From code, `repo_index.cache.PersistentCache(path, access=…, allowed=…)` replaces `FactCache`. `allowed` is asked for each
file before it is read from the cache and again before it is written, so a caller can connect it to #9.
A hit still verifies the source blob. An authorized hit skips extraction and uses the same linker.

- **What is stored:** facts per file, keyed by repository, access scope, path, blob, and a digest of the
  extractor's own code and Python version. A changed extractor finds nothing old.
- **Build selection is not in the key.** Facts do not depend on features or `cfg`. Those are applied when
  the graph is linked, and it is linked again every time. So a feature switch extracts nothing.
- **Damage:** each row has a digest over key and body. A bad digest, unreadable compressed data or
  invalid fact wrapper causes re-extraction. Very large fact representations are left out. If the
  file itself is broken, the build goes on without it and says `unavailable`. `clear` then removes it.
- **Bounds:** a fact can decode to at most 16 MiB. The in-memory write batch holds at most 4 MiB of
  compressed facts and flushes before it grows past that. Facts outside these limits can still be
  extracted for the current build.
- **Interrupted writes:** rows are published in whole transactions. A killed process loses its last batch.
- **Size:** 256 MB unless set otherwise. The rows used longest ago go first. The journal can briefly need
  as much again.
- **Withdrawal:** `withdraw` removes a blob or a repository for every access scope, overwrites the bytes in
  the file, and bars them until `reinstate`. It raises if it could not. Copies, backups and what the disk
  itself keeps are out of its reach.
  In a damaged file it raises instead, because rows can be out of reach there. Then use `clear`.
  The read path checks withdrawal in the same SQLite snapshot as the stored row and discards a pending
  entry that another connection withdrew. The cache's storage policy does not supply permission to
  acquire or index source data.
- **Not protected** against somebody who can write the file. The digests find damage, not forgery. The file
  is created readable by its owner only.

`python3 -m repo_index.cache_benchmark 1000 10000`, invented files, one process per row, one run on a
shared 4-core machine. The index digest of every warm build equals that of the clean one:

| Files | Build | Extracted | Facts, s | Relink, s | Peak memory, MB | Disk, MB |
|---|---|---|---|---|---|---|
| 1,000 | No cache | 1,002 | 0.25 | 0.18 | 55 |  |
| 1,000 | Empty cache | 1,002 | 0.34 | 0.16 | 58 | 1.6 |
| 1,000 | Nothing changed | 0 | 0.05 | 0.20 | 58 | 1.6 |
| 1,000 | 1% of files changed | 10 | 0.06 | 0.17 | 59 | 1.6 |
| 1,000 | A feature switched on | 0 | 0.06 | 0.19 | 58 | 1.6 |
| 1,000 | Back to the first commit | 0 | 0.06 | 0.16 | 59 | 1.6 |
| 10,000 | No cache | 10,002 | 2.45 | 3.02 | 317 |  |
| 10,000 | Empty cache | 10,002 | 4.02 | 3.10 | 319 | 15.7 |
| 10,000 | Nothing changed | 0 | 0.72 | 3.04 | 332 | 15.7 |
| 10,000 | 1% of files changed | 100 | 1.03 | 2.88 | 332 | 15.9 |
| 10,000 | A feature switched on | 0 | 0.78 | 3.32 | 332 | 15.9 |
| 10,000 | Back to the first commit | 0 | 0.73 | 3.36 | 332 | 15.9 |

The cache saves the parsing. Linking stays, and at 10,000 files it is most of a warm build.

For several lookups, `Index.find_many(names)` scans the linked index once. It preserves the same
exact, alias, and suffix priority as `find`. The benchmark times 120 synthetic lookups through both
paths on each warm index and checks their results for equality.

## How it stays correct

1. `source.py` rehashes the commit, the whole tree and every blob. A truncated listing is refused.
2. `facts.py` extracts facts per file, as a pure function of path and blob.
3. `link.py` turns all facts into symbols and edges. It cannot tell reused facts from new ones, so
   an incremental refresh and a clean rebuild give the same bytes.
4. `index.py` compares two indexes. Drop everything in `stale_keys(changes)` from caches,
   embeddings and answers.

| Change | Reported as |
|---|---|
| Body, signature or `cfg` edited | `changed` |
| Feature selection or manifest feature changed | `activation_changed` |
| Declared public and its signature changed, or it is gone | also `interface_changed` |
| Same text, new line or blob | `relocated`: meaning kept, citation stale |
| A name now resolves elsewhere, inside or outside the repository | `rebound` |
| Anything that depends on the above | `invalidated`, or `possibly_invalidated` by method name |

Pull requests are indexed under their own scope (`pull/7`) and never replace `main`.

## Between repositories

`across([core, os])` links Rust uses in one repository to items in the other, and `upgrade(old, new, [os])`
lists what moving a pin puts at risk. An edge exists only if the commit that the manifest or lock file
names is the commit that was indexed. Everything else is a gap with a reason, never a guess:

| Reason | Meaning |
|---|---|
| `pinned_elsewhere` | Pinned to another commit than the one indexed |
| `not_pinned` | A branch or tag, and no lock file that settles it |
| `pins_disagree` | The manifest and a lock file, or two lock files, name different commits |
| `not_found` | The pinned revision has no such item that the index can see |

`active` is `unknown` if the dependency asks for features that the other index was not built with.
Core and OS have no Cargo dependency on each other today, so on the real repositories this finds none.
OS names its Core revision in a file of its own, which is not read.

## Limits

- Between repositories, only Cargo `git` dependencies are followed, and glob re-exports are not.

- Lexical, not a compiler. Macros are not expanded, so items they generate are absent.
- Types are not inferred. Method calls match by name and are marked `name-only`.
- `asserted_in` follows names into assertions and through local variables. It misses assertions in
  helper functions, and does not say that the assertion is strong enough.
- `public` is what the declaration says. A public item in a private module still counts.
- A schema definition cites its whole file, not its own lines.
- `drift` cannot judge meaning. A path inside a crate that is written short is not reported.
- Workflows are read by a line scanner that does not model anchors or flow-style jobs.
- An unparsed file is listed in `skipped` with a reason. Absence of a symbol there proves nothing.
- Parsing hostile repositories needs the isolated worker from #12. This code only bounds input size
  and turns parse failures into gaps.
- A rename is a guess: same shape, one candidate. `history` stops at anything less certain.
- An edge is a textual reference. It does not show that code runs, is tested or is correct.
