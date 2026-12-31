# Search by meaning (#167)

`retrieval` finds passages by their words. This module adds vectors and a reranker on top of it. **There is
no model here.** Both providers are stand-ins, and any real one is refused until its trial is approved.

```python
service = SemanticService(corpus, refs, actor, embedder=WordEmbedder(), reranker=OverlapReranker(),
                          settings=Settings(mode="fused", lexical_anchor=True, least_similarity=5_500))
pack = service.retrieve(access, Query(text, {repository: "main"}), now)
```

`SemanticService` is a `retrieval.Service`: the same rights checks, pack, export and trace.

## Steps

| Step | What happens | Right asked for, just before |
|---|---|---|
| 1 | Find the passages in reach | `retrieval` |
| 2 | Bring this reader's vectors up to date, 64 texts at a time | `embedding`, held while the model reads |
| 3 | Compare the question with these vectors, exactly and in whole numbers | |
| 4 | Join with the word ranking by reciprocal rank fusion: only places count | |
| 5 | Let the reranker order the first 20. It adds and removes nothing | `rag`, held while the model reads |
| 6 | Add up to two neighbours of the best three | They must be in reach already |
| 7 | Choose: no repeats, at most two passages per file while others wait, within the token limit | |
| 8 | Build the pack, and later export it | As in `retrieval` |

If the policy epoch moves between steps 2 and 7, the search starts over.

- **Neighbours** need an edge of at least the set confidence, read at the same commit, and an evidence class
  on the list. `Corpus` keeps resolved edges. `Graph` can add ambiguous and name-only ones.
- **Repeats** are the same lines, or the same words in one project. The same words in another project are kept.
- **Tokens** are counted as bytes of the passage as printed, with its citation. That is never too low for a
  tokenizer that takes at least one byte per token, and usually a few times too high.
- **No answer** when neither words nor vectors reach their limit, or when a code name in the question is in no
  result.

## Model identity

`Model` names the build digest of the `model.manifest` (#11), tokenizer, pooling, both prefixes, vector size,
normalization and quantization. The service fixes it at the start. Each answer names the model that gave it,
and another one is not believed.

| Refused at the start | Code |
|---|---|
| Anything hosted | `hosted_model_refused` |
| Anything not marked synthetic | `model_not_authorized` |
| A missing or malformed part | `incomplete_model_identity` |

## When a model fails

The search goes on with words only, and the pack says so in `search.used` and `search.downgraded`. A failed
reranker leaves the order as it was. No other model is tried.

| `downgraded` | Cause |
|---|---|
| `embedding_unavailable`, `embedding_failed` | It cannot be reached, or raised anything. Its message is dropped, since it could quote a passage |
| `embedding_model_changed` | Another model answered |
| `embedding_vector_…` | `count_mismatch`, `size_mismatch`, `not_whole_numbers`, `out_of_range`, `empty`, `not_normalized` |
| `vectors_too_large` | They do not fit in `vector_bytes` |
| `reranking_…` | The same, and `score_count_mismatch`, `score_not_a_whole_number` |

One bad vector discards the reader's whole set.

Before asking an embedder for passage text, the service checks the complete projected reader partition
against `vector_bytes` and makes room in the shared cache. Over-budget requests fall back to lexical
search. Nearest-neighbor selection retains only the best `depth` candidates. When an embedding failure
triggers fallback, opted-in pinned counterevidence must still fit in the lexical context.

When a guarded search falls back because of the character budget, the lexical
pack still has to hold both sides of any permitted pinned dispute. If they
do not fit together, the service abstains before handing anything to the
embedding provider.

## What a reader's vectors depend on

One set per principal, purpose, audience and projects. Two readers never share a vector, not even of the same
file, so neither the time nor the count tells one about the other. Sets are bounded in number and bytes.

| Event | Effect |
|---|---|
| Passage dropped from the corpus | Its vector is gone before `drop` returns |
| Any right withdrawn | At the next question that gets past the first check, other readers' sets go, and this one loses what is no longer allowed |
| Nothing in reach any more | The set goes |

Passages out of reach do not touch the ranking: a test compares a corpus that holds a barred file with one
that does not, and both give the same pack.

## Measured on practice questions

```bash
PYTHONPATH=src python3 -m semantic_retrieval.quality --full
```

`practice-1.0.0.json` has two invented projects and 56 questions on seven subjects: zero-knowledge proofs,
secure aggregation, federated learning, Rust, OS architecture, privacy accounting and formal verification. They
ask directly, in other words, with a false premise, or for something no file says. 29 are for tuning, 27 for
testing. **The author of the search wrote them and could see all of them, so they are practice and not
evidence.**

The least similarity comes from the tuning questions alone. It is the lowest at which no more questions
without an answer get one than with words alone. That gave 5,500 of 10,000. On the 27 test questions:

| | Words | Vectors | Both | Both, reranked |
|---|---|---|---|---|
| Recall@5, and the same @10 (17 with an answer) | 0.47 | 0.24 | 0.47 | 0.47 |
| MRR | 0.44 | 0.21 | 0.41 | 0.47 |
| nDCG@10 | 0.45 | 0.21 | 0.43 | 0.47 |
| Abstention precision | 0.44 | 0.41 | 0.40 | 0.40 |
| Abstention recall (10 without an answer) | 0.70 | 0.90 | 0.60 | 0.60 |
| Citations that the files bear out, all 56 questions | 183 of 183 | 19 of 19 | 197 of 197 | 197 of 197 |
| Time, median (95th percentile), ms | 5.7 (8.5) | 7.2 (8.4) | 7.4 (10.5) | 7.5 (11.3) |

Peak memory of the whole run was 32 MB. Recall@5 by kind and by project, all 56 questions:

| | Words | Both | Questions |
|---|---|---|---|
| Direct | 0.93 | 0.93 | 14 |
| False premise: the passage that contradicts it is found | 0.57 | 0.57 | 7 |
| **In other words** | **0.07** | **0.07** | 14 |
| Core | 0.56 | 0.56 | 25 |
| OS | 0.40 | 0.40 | 10 |

- **The stand-in does not help.** A lower limit would find up to 4 more of the 18 tuning answers, and would
  answer 10 more of the 11 questions that have none.
- **Words alone miss nearly every reworded question.** They abstain, so nothing wrong is shown. This is what a
  real model would have to improve.
- **On the test questions "both" answers one more unsupported question than words do**, although it did not on the
  tuning questions. Eleven such questions are too few to set a limit that holds.
- Words alone also answer 4 of 21 unsupported questions, with real passages on the same subject. A caller must read them.


## Limits

Synthetic promotion checks compare matched questions and preserve each distinct expected evidence
span the lexical arm recovered. Citation or repository-scope errors reject an arm, as do missing
required counterevidence and newly unsupported contexts. Confidence intervals group cases by task
family. Generated practice reports break out results by family, project, task and topic using the
same packs and denominators as the matched comparison. Lexical stays the default until separately
authorized evaluation demonstrates benefit.

- Nothing here says how a real model would do. The aim of #167, ten points more recall@5, needs an approved
  model and a held-out set from someone else.
- The least similarity belongs to one model and one kind of question. Set it again for each.
- Vectors are compared one by one. With 4,219 passages and 256 numbers each, a question takes 66 ms
  and the first one 0.6 s; time grows with the number of passages. Larger sets need compiled code or an
  approximate index, and that index must be separate for each reader too.
- A reranker reads up to 20 whole passages, which takes a real model far longer than the stand-in.
- Rights are checked per file. The limits of `retrieval` apply as well.

### Calibration and evidence eligibility

The default search mode is lexical. Explicit semantic and fused modes remain available for
experiments. Set `lexical_anchor=True` to permit those modes to reorder an eligible lexical
context. On missing eligibility, name mismatch, or any change to the set of cited passages,
the service returns the lexical result. It also keeps lexical order when the character budget
would trim any part of the unfiltered context. This constraint does not validate downstream claims.

`PYTHONPATH=src python3 -m semantic_retrieval.quality --generated --seed 235` builds separate
practice repositories for tuning and test. Each split has ten independently authored families
and 50 queries. The test corpus is unavailable to tuning. The report compares lexical, semantic,
RRF, reranked and guarded arms, counts newly unsupported contexts on matched queries, and
reports exact family-level bounds. These are development results with synthetic adapters.

A host can attach `Hints` to an experimental semantic service. Authority and counterevidence
refer to exact `Pin` values, including repository, commit, tree, source identity, blob, path,
symbol and lines. Old pins or records outside the retrieval and context rights do not influence
ranking. Exact code names precede authority, and ties keep the existing rank order. When a
registered contradiction enters the context, both sides must fit or the context is withheld.
A hint points to evidence for review and does not decide which claim is correct.
