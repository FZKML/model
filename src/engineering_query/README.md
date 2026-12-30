# Engineering queries (#144)

Answers questions about pinned revisions of Core and OS with exact citations, or says that it has no
answer. Offline and deterministic, with no model. The command line reads **invented** repositories only.

```bash
export PYTHONPATH=src
python3 -m engineering_query ask src/engineering_query/examples/regression.json
```

It joins existing modules and decides nothing they already decide:

```mermaid
flowchart LR
  Q[request] --> E[Engine]
  S[signed-in session] -->|policy, retrieval.Access| E
  E -->|readable files only| V[View]
  V --> I[repo_index] & G[spec_graph] & C[claim_graph]
  I & G & C --> F[items] -->|every citation read again| A[sealed answer]
```

## Questions

| `question` | Answer |
|---|---|
| `definition` | The exact lines, and whether the code is active under the pinned build selection |
| `specifications` | Sections that name the symbol, and rules it implements, with the places that state the same or another value |
| `dependencies` | What it refers to, and what its manifest declares, with the pin to another repository |
| `affected` | Callers, tests and documents that reach it, each with the next step of the chain |
| `evidence` | Claims about it, or one claim by name: runs, reruns, statements, what speaks against it, assumptions |
| `changes` | Before and after between two commits. Follows a rename only if there is one candidate |
| `regression` | What a change puts at risk: callers, tests, removed tests, rules, obligations, claims |
| `gaps` | Missing tests, assertions, rules and claims, open obligations, contradictions |

`changes` and `regression` also accept no symbol, for the whole revision.

Hosts checking a statement can call `declared_value(view, citation)` with a view they are
authorized to read. It validates the exact location of a registered normative interval or
parameter and returns its parsed value, including any units and stage. The result describes
the declaration at that pin. The rule trace still controls claims about implementation agreement.

## Request

[`request-1.0.0`](../../schemas/engineering_query/request-1.0.0.json) names the caller, purpose, audience,
destination, symbol, and for each repository a **full** commit and an optional `base`. It holds no
permission. If caller, purpose or audience differ from the signed-in session, it is refused.
`destination: local_model` needs the `rag` right as well as `retrieval`.

## When there is no answer

An abstention is `NO_DECISION`. It may still list what was found, so a person can look.

| Reason | Meaning |
|---|---|
| `no_readable_answer` | Not there, or not readable by this caller. The two are not told apart, not even for a mistyped commit |
| `ambiguous_symbol` | Several symbols match. Ask again with one of the listed keys |
| `ambiguous_rename` | Several new symbols have the same shape |
| `no_base_revision`, `only_in_base_revision` | The comparison lacks one side |
| `no_evidence_found` | The symbol exists, and nothing readable refers to it. That is not evidence of absence |
| `claim_not_supported`, `claim_contradicted` | Nothing covers the claim, or something live speaks against it |
| `citation_mismatch` | The pinned bytes do not bear out a citation. Nothing is shown |
| `rights_changed` | Rights kept changing while the answer was made |

`findings` lists what a reader must not assume, for example `cross_repository_use_not_resolved`,
`matched_by_name_only` or `test_removed`.

## Why it can be relied on

- **Unreadable files leave no trace.** Each view is indexed from the readable files alone. A barred
  caller is not shown, not counted and not named. An answer always says that others may exist.
- **Hidden evidence never makes a claim look better.** If a node behind a supported claim is
  unreadable, the claim is `insufficient`. A rule stated in an unreadable place is not `linked`.
- **Rights are asked again for every question** and held while the answer is sealed. Only indexed
  views are cached, by the exact set of readable files, so a lost right never meets an old view.
- **Citations are read again** from the pinned blob: hash, lines, and the symbol's name in them.
- **`check` asks again.** Any difference is `stale_answer`: a moved branch, a withdrawn revision, a
  lost right, revoked evidence, or an edited answer.
- **Another repository is judged at the commit it pins.** If the OS still pins the base of a change in
  Core, its users of the base are listed: they are what an upgrade would touch.
- **A duty that got easier is named.** `obligation_dependency_dropped` and the like appear even if no rule
  changed. If the reader may simply not see a side, it is `obligation_change_not_judged`.
- **Claims stay separate.** `stated`, `observed`, `reproduced` and `supported` are separate notes.
  A statement supports nothing, and `supported` is not accepted.

## Rendering and replay

Serving or replaying an answer verifies the backing Git bytes for each emitted
citation while holding the current grant. Each cited file is read once in the
final check, including when several spans cite it. Warm indexes and line caches
can still help locate evidence. A missing or substituted backing blob produces
a citation mismatch. A registered revision or ref change during validation
causes the engine to rebuild the answer against the current workspace.

## Replay

`python3 -m engineering_query demo` asks 15 questions over two revisions and then withdraws a right, a
commit and the branch head. [`replay.json`](examples/replay.json) is the expected output, and a test compares it.
In the [example world](examples/world.json) the second revision renames `half_even`, deletes its test,
changes a numeric range in the specification and the code, and rewrites `checked_sum`. The OS has its
own `checked_sum` and pins the first revision of Core.

## Timing

`python3 -m engineering_query bench 100 1000`, one run on a shared 4-core machine, seconds:

| Symbols (files) | Question | Cold | Warm | Of that, not rights: cold | warm |
|---|---|---|---|---|---|
| 100 (6) | `definition` | 0.50 | 0.52 | 0.013 | 0.005 |
| 100 (6) | `regression` | 0.85 | 0.82 | 0.038 | 0.023 |
| 1000 (42) | `definition` | 2.18 | 2.12 | 0.087 | 0.005 |
| 1000 (42) | `regression` | 3.45 | 3.34 | 0.140 | 0.023 |

Nearly all the time goes to the rights engine (#9), which verifies stored records again for each file.
So the cache helps little in total. Skipping those checks would be faster and is not done.

## Limits

- Inherits the limits of the [index](../repo_index/README.md): lexical, no macros, no inferred types.
  Method calls matched by name are counted in `findings`, not listed.
- Uses across repositories follow Cargo `git` dependencies only, and only where manifest and lock file
  name the commit in the request, or its base. Otherwise the answer says `cross_repository_use_not_resolved`.
  Glob re-exports, macros and method calls are not followed there.
- Rules and claims are those that the operator registered. There is no loader for the real Core and OS here.
- An answer holds at most 400 items, and says how many were left out.
- Rights attach to content. Two files of a repository with the same bytes have the
  same rights, so a grant for one also shows the path of the other.
- That an answer can come out `insufficient` for a hidden reason can tell a persistent caller that
  something is hidden. It does not tell what or where.
- The sessions and signatures use the shared-secret stand-in of #5.
- Nobody independent has reviewed this.

## Pinned files copied between repositories

`dependencies`, `affected`, and `regression` can include an `imported_file` relation
from an operator-registered #41 graph. All items with the same import subject belong
to one relation. Its citations bind the PIN line, checksum entry, Core file, and OS
copy at their exact Git objects. The query checks the repository and full commit in
PIN and the graph's direct dependency edge. It requires readable snapshots
for both sides, including the pinned Core commit when comparing to a candidate.

`current_consumption` names matching pinned and imported bytes. `unknown` with
`imported_bytes_differ` shows that the authorized copy does not match the pin.
`hypothetical_upgrade` cites a requested candidate and distinguishes changed bytes
from an unchanged blob at a new revision. A different revision can still require
a new review. Projected impact follows only graph nodes with authorized byte
evidence and labels prior reviews `historical_if_upgraded`. It grants no release or
compatibility standing. Comparing two authorized OS inventories with a re-pin cites
both confirmed edges and identifies which imported copies changed. Removing a
checksum entry is a manifest change, not proof
of physical deletion or a complete dependency inventory.

```sh
PYTHONPATH=src python3 -m engineering_query import-demo
python3 tools/run_tests.py test_engineering_imports test_release_link
```

The example has 16 copied files, two byte differences at a hypothetical Core
revision, and no dependency from its unrelated kernel to the imported fixtures.
