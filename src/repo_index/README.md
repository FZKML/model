# Repository index (#13)

A static index of one commit, bound to repository, commit, tree and blob ids. It reads Git objects.
It never checks out, builds, imports or runs product code.

```bash
PYTHONPATH=src python3 -m repo_index find --repo github.com/fzkml/fzkml --git ../fzkml \
  --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf evaluate_batch
```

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
| Same text, new line or blob | `relocated`: meaning kept, citation stale |
| A name now resolves elsewhere, inside or outside the repository | `rebound` |
| Anything that depends on the above | `invalidated`, or `possibly_invalidated` by method name |

Pull requests are indexed under their own scope (`pull/7`) and never replace `main`.

## Limits

- Lexical, not a compiler. Macros are not expanded, so items they generate are absent.
- Types are not inferred. Method calls match by name and are marked `name-only`.
- Workflows are read by a line scanner that does not model anchors or flow-style jobs.
- An unparsed file is listed in `skipped` with a reason. Absence of a symbol there proves nothing.
- Parsing hostile repositories needs the isolated worker from #12. This code only bounds input size
  and turns parse failures into gaps.
- An edge is a textual reference. It does not show that code runs, is tested or is correct.
