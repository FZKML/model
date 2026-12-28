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
