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

A ranking attempt restarts when the permission epoch or a requested corpus changes. The final live
hold also checks that requested refs still point to the indexed commits. If the context filter or
character budget removes the only passage supporting a requested code name, the answer abstains.
Export requires the pack's original principal, purpose and audience, and checks its exact citations
again inside the destination's rights hold.

## What a caller can learn

At each permission boundary, the retrieval adapter selects only identities with an applicable
decision hint. It verifies the current purpose and audience before sending those identities to the
policy engine's bounded batches. The same engine authorizes every use. The synthetic timing tool
`tests/retrieval_scope_measure.py` measures this path with generated histories from `tests/policy_measure.py`.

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

### Words that mean the same (off by default)

`Service(..., alike=alike.load())` uses a word list that a person wrote (`alike-1.0.0.json`). It applies only
to a word of the question that is **in no passage this reader may search**. The others in its groups then
count as that word, in the score and in the 40% rule, but only in a passage that also holds one of the
question's own words. A stand-in supports a match and never makes one. A code name still has to be found as
written.

| | Without | With |
|---|---|---|
| Invented repositories: a rule asked for in other words | 0 of 8 | 8 of 8 |
| Invented repositories: every other kind of question | All right | All right |
| Pinned Core and OS: expected passage in the top five | 24 of 32 | 24 of 32 |
| Pinned Core and OS: abstained when there was no answer | 10 of 12 | 10 of 12 |

**It has not shown a gain on real text.** The first row uses one fixed wording, which the list happens to
cover. The practice questions of #167 that were reworded freely did not improve either. The list never
applies to a word that occurs somewhere, and in a large repository most words do. That also keeps it safe.

The pack does not say that a passage was found through the list.

## What is kept between questions (#159)

Each reader (principal, purpose, audience and projects) has an inverted index of its own: for every word,
the passages that hold it and how often. It covers the passages this reader may search now and no others,
so its counts give the same BM25 numbers as reading them all.

| Kept | Limit (`Limits`) | Thrown away when |
|---|---|---|
| Index per reader | 8 indexes, 256 MB | Another reader's question follows a change of rights. Its own is corrected by the difference |
| Rankings: passage ids and scores | 1,024, 8 MB | Rights, expiry, commit or content in reach change |
| Word counts per passage | 64 MB (`Corpus(word_bytes)`) | The passage leaves the corpus |
| Which packs may be exported | 4,096 | Never by itself. An older pack is refused with `unknown_pack` |

- Whatever was used longest ago goes first. Sizes are estimates that are equal on every machine.
- During construction, the index checks each prospective posting against the estimated bytes available
  after accounting for the retained reader partitions. If the complete partition cannot fit, scoring
  uses the scan across the authorized passages. A partial postings index never scores the question.
- `Corpus.drop` removes the words from every index before it returns. `Corpus.forget(repository)` makes
  room for the same repository at another commit. A change in one project leaves indexes of others alone.
- After a withdrawal, the next question that gets past the first check removes the words, whoever asks it.
  Until then they stay in memory, and nobody is shown them.
- No question text is kept, only its digest. `kept()` reports sizes, for governance only.
- One service serves one thread at a time, as before.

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
and the best passage stays under the 40% limit. With the word list below "Ranking" all of them are found.

The wording is regular, so the first rows only show that nothing breaks as the corpus grows. They are not
a score for real questions; the section above is closer to that. Lexical search alone gave the same rows.
Times are from one run on a shared machine and use a stand-in for the rights engine. The real one takes
far longer, see the limits.

## Speed with and without the index

`python3 -m retrieval.speed 1000 10000 50000 100000` asks 30 different questions of each kind, after one
question that builds the index. Ranking alone, median (95th percentile), in ms:

| Passages | | Rare word | Code name | Common words | Word that is nowhere |
|---|---|---|---|---|---|
| 1,018 | reading all | 1.8 (2.0) | 3.9 (4.1) | 3.0 (3.2) | 1.9 (1.9) |
| | index | 0.10 (0.13) | 0.40 (0.44) | 0.35 (0.39) | 0.08 (0.11) |
| 10,013 | reading all | 19.7 (20.3) | 41.8 (42.3) | 32.6 (33.6) | 20.3 (20.8) |
| | index | 0.20 (0.23) | 2.5 (2.7) | 2.4 (2.6) | 0.18 (0.21) |
| 49,994 | reading all | 108 (110) | 232 (316) | 179 (264) | 109 (113) |
| | index | 0.83 (0.91) | 16.1 (17.3) | 14.8 (15.9) | 0.83 (1.2) |
| 99,971 | reading all | 225 (230) | 494 (662) | 376 (539) | 237 (247) |
| | index | 1.6 (1.7) | 38.2 (43.9) | 36.0 (40.7) | 1.5 (1.7) |

| At this many passages | 1,018 | 10,013 | 49,994 | 99,971 |
|---|---|---|---|---|
| First question, reading all, ms | 24 | 244 | 1,300 | 2,728 |
| First question, building the index, ms | 29 | 294 | 1,556 | 3,297 |
| After a withdrawal, reading all, ms | 2.4 | 26 | 136 | 311 |
| After a withdrawal, index corrected, ms | 0.5 | 3.3 | 20 | 46 |
| Same question again, ranking from the cache, ms | 0.03 | 0.12 | 0.7 | 1.5 |
| Permission checks with the stand-in, ms | 0.1 | 0.9 | 4.5 | 9.5 |
| Building and sealing the pack, ms | 3 to 4 | 3 to 4 | 4 to 5 | 3 to 4 |
| Whole question, rare word, reading all → index, ms | 8.0 → 6.0 | 27 → 7.3 | 120 → 12.6 | 243 → 18.6 |
| Index, estimated MB | 1.0 | 9.8 | 48.9 | 97.8 |

- The first question costs about a fifth more with the index. Every later one costs less.
- Peak memory of the process was the same both ways (235 MB at 49,994 passages, 445 MB at 99,971), because
  building the test corpus needs more than searching it.
- Estimates against real memory at 4,219 passages: word counts 3.6 against 4.1 MB (13% too low), index 4.1 against 3.1 MB (33% too high).
- One run per size on a shared four-core Linux machine, Python 3.13. The passages are short and regular.

`tests/retrieval_oracle.py` keeps the old search word for word. `tests/test_retrieval_index.py` asks both
the same 1,000 seeded questions, with three readers, while rights, claims, names, links and the clock change,
also in the middle of a question. Packs and traces are equal in all 1,000. The questions on the pinned
repositories above also give the same figures as before.

**One intended difference:** a claim whose status ends while a question is being answered is no longer
shown. The old code could still put it in that one pack, and only refused the export.

## Limits

- The rights engine scans its ledger for each source. A few hundred files take tens of seconds per
  question. It needs an index (#9) before real use.
- Rights attach to a whole file, not to lines.
- An edge between two readable passages may have been resolved with the help of an unreadable one.
- Response time is not hidden.
- Packs can be exported only by the service that made them, and not after a restart.

`Limits.traces` caps the number of governance traces retained in memory. A cap of
zero retains none. Pack and trace subject numbers continue to advance after eviction.
`kept()` reports ranking hits, misses and retained trace count for local measurement.
