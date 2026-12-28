# Review packet: rights

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

May each source, dependency, model and dataset be used for exactly the operation asked, and does the engine refuse when that is not shown?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml-os | `d08dab5e2708404483e1245f33223eed7237a7ba` |
| FZKML/fzkml | `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` |

A review covers these commits only.

## Scope in this repository

- `DCO`
- `LICENSE`
- `schemas/rights/`
- `src/engineering_query/`
- `src/intake/`
- `src/memory/`
- `src/policy/`
- `src/retrieval/`
- `src/semantic_retrieval/`
- `src/specialization_plan/`

## Expertise needed

Software and content licensing, ideally a lawyer. Apache-2.0, share-alike terms, model licences and database rights.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `LICENSE` | terms of this repository |
| model | `DCO` | sign-off text |
| model | `src/policy/engine.py` | one decision per operation |
| model | `src/intake/lifecycle.py` | acquisition and withdrawal |
| model | `src/memory/holders.py` | copies that have to go |
| model | `src/retrieval/access.py` | rights at question time |
| fzkml | `LICENSE-MAP.md` | Core's licences |
| fzkml-os | `compliance/dependencies.md` | OS dependencies |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_policy
python3 tools/run_tests.py test_intake
python3 tools/run_tests.py test_memory
python3 tools/run_tests.py test_retrieval
```

## Accept only if

1. The eleven operations are the right ones, and none implies another.
2. Withdrawing a grant stops every later use the reviewer tries.
3. Missing sign-offs on existing commits are resolved by the people who wrote them.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- No model or dataset has a rights decision.
- A decision is an engineering record. It is not legal advice.
- Attribution promised by a requester is not checked.
