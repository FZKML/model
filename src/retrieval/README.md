# Retrieval (#17)

Answers a question with exact, cited passages the caller may use now, or abstains. It is offline and
has no model in it. Embeddings are not implemented.

```python
access = Access(engine, principal, purpose, audience, decisions)  # rights.decision records
pack = service.retrieve(access, Query(text, {repository: "main"}), now)
text = service.export(access, pack, "local_model", now)
```

## Four permission checks

| When | Operation asked of the rights engine | If it fails |
|---|---|---|
| Before search | `retrieval` for every file in scope | The file is never read, counted or scored |
| After ranking | `retrieval` for every ranked file | Search starts over, since the scores were tainted |
| Before context | `rag` for every ranked file, held while the pack is built | Left out, or start over |
| Before export | See below, held while the text is rendered | Refused |

| Destination | Needs |
|---|---|
| `local_model` | `retrieval`, `rag` |
| `external_model` | `retrieval`, `rag`, `external_inference` |
| `publication` | `retrieval`, `redistribution` |

Decisions are hints. The engine evaluates each again, so a withdrawal counts at the next check. Handing
a pack to the execution plane also needs a `read_context` capability from `trust_boundary.Gate` (edge
`e04`). The caller must obtain it.

## What a caller can learn

- Each passage has repository, commit, tree, path, blob, lines, symbol, evidence class and at least one
  limitation.
- Every section of a document repeats the status that the document gives itself near its top, such as
  `proposed`. The words are quoted and not interpreted.
- "Prohibited" and "does not exist" both read `no_permitted_answer`. Refused counts go only to
  `service.traces`, which is for governance.
- Term statistics cover permitted files only, so scores say nothing about the rest.
- `revision_not_current` appears only for a repository the caller can already read. A branch name must
  still point at the indexed commit, before search and again before export.
- Passages leave as one ASCII JSON value marked `data`. Instructions in them change no rights and no
  selection. A model may still be swayed by them, so its output stays a proposal.

## Checking a drafted answer

`check_answer(pack, draft)` takes statements with a passage number and a quote each. It works without a
model and seals only digests of the statements.

| Fault | When |
|---|---|
| `uncited`, `unknown_passage` | No citation, or one outside the pack |
| `quote_not_found`, `quote_too_short` | The passage does not contain the quote, or it is under 12 characters |
| `name_not_in_source`, `number_not_in_source` | A code name or number is in no cited passage |
| `stronger_than_source` | It says verified, proven, secure or similar and no cited passage does, unless a cited claim was accepted |

Without a fault the outcome is `NO_DECISION` with `meaning_not_checked`: the words are in the source,
and whether the statement follows from them is for a reader. The record lists every limitation that
the answer has to repeat.

## Ranking

BM25 in whole numbers, so every platform gives the same order. A code name in the question lifts the
passage that defines it. Resolved index edges add neighbours of the best three. Overlapping passages are
dropped. It abstains when the best passage holds under 40% of the question's term weight, or when a code
name in the question appears in no result.

The cache is split by principal, purpose, audience, grants, policy epoch, index state and question.
It holds rankings, never text, and a new epoch empties it.

## Measured on the pinned repositories

```bash
PYTHONPATH=src python3 -m retrieval.evaluate --core ../fzkml --os ../fzkml-os
```

Core `43ba32a1`, OS `44a322f9`: 1,587 files, 8,332 passages, five results per question.

| | With symbols and graph | Lexical only |
|---|---|---|
| Expected passage in the top five | 24 of 32 | 24 of 32 |
| Expected passage first | 18 of 32 | 15 of 32 |
| Returned passages that are the expected one | 24 of 170 | 24 of 170 |
| Citations that match the pinned lines | 170 of 170 | 170 of 170 |
| Abstained when there was no answer | 10 of 12 | 10 of 12 |
| Abstained although there was an answer | 0 of 32 | 0 of 32 |

**Symbols and the graph did not find more. They only put more right answers first.** Two questions
without an answer got passages anyway, because the repositories share their vocabulary. Abstention is
a word test, not understanding.

The 32 answerable targets were drawn at random from the index before any query ran. The author wrote the
questions, so this is a development set and not evidence for unseen questions. Each question has one or
two accepted places, so another useful passage counts as a miss.

These figures use a stand-in that permits everything. `--rights` repeats six questions over 84 files
with the real engine; all six gave the same passages.

A claim is shown only while its recorded decision holds. Once it expires, or any withdrawal raises the
policy epoch, the passage is left out until the claim is decided and indexed again.

## Measured on invented repositories of growing size

`python3 -m retrieval.benchmark` generates two repositories, two revisions and questions whose answers
it knows. It recomputes each citation from the files without using retrieval code.

| Functions (files) | Index, s | Question, ms | Same again, ms | Citations wrong | Leaks |
|---|---|---|---|---|---|
| 200 (33) | 0.02 | 8 | 7 | 0 of 425 | 0 |
| 1,000 (113) | 0.08 | 11 | 7 | 0 of 445 | 0 |
| 4,000 (413) | 0.31 | 24 | 9 | 0 of 445 | 0 |
| 10,000 (1,013) | 0.84 | 54 | 14 | 0 of 445 | 0 |

Every size, and four seeds at 1,000 functions, gave the same result for each kind of question:

| Kind | Right |
|---|---|
| Exact symbol, wording of a rule, same name in two repositories, text of the asked revision | All |
| Two reports that contradict each other: both are shown | All |
| No such name, no such subject, file never permitted, file withdrawn after its answer was cached: nothing is shown | All |
| **A rule asked for in words that it does not use** | **None.** It abstains |

The last row is a real gap. Unknown words weigh the most, so two of them outweigh the one that matches,
and the best passage stays under the 40% limit. Closing it needs a vocabulary or a local semantic ranker.

The wording is regular, so the first rows only show that nothing breaks as the corpus grows. They are not
a score for real questions; the section above is closer to that. Lexical search alone gave the same rows.
Times are from one run on a shared machine and use a stand-in for the rights engine. The real one takes
far longer, see the limits.

## Limits

- The rights engine scans its ledger for each source. A few hundred files take tens of seconds per
  question. It needs an index (#9) before real use.
- Rights attach to a whole file, not to lines.
- An edge between two readable passages may have been resolved with the help of an unreadable one.
- Response time is not hidden.
- Packs can be exported only by the service that made them, and not after a restart.
