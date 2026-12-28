# Review packet: provenance

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Can a recovered archive, register entry, claim or citation be traced to exactly one source, and does a change or withdrawal of that source reach everything built on it?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |

A review covers these commits only.

## Scope in this repository

- `src/archive/`
- `src/claim_graph/`
- `src/literature/`
- `src/recovery/`
- `src/register/`
- `src/remote_evidence/`
- `src/semantic_overlay/`
- `src/source_identity/`
- `src/spec_graph/`
- `src/traceability/`

## Expertise needed

Records management, digital preservation or research integrity. Git object identity.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `src/recovery/baseline.py` | reconciled history |
| model | `src/register/plan.py` | research register |
| model | `src/source_identity/identity.py` | repository and object identity |
| model | `src/claim_graph/assess.py` | support and withdrawal |
| model | `src/traceability/pin.py` | links between Core and OS |
| model | `src/remote_evidence/sync.py` | copies elsewhere |
| model | `src/spec_graph/extract.py` | rules and the code behind them |
| model | `src/literature/catalogue.py` | published results |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_recovery
python3 tools/run_tests.py test_register
python3 tools/run_tests.py test_source_identity
python3 tools/run_tests.py test_claim_graph
python3 tools/run_tests.py test_release_link
python3 tools/run_tests.py test_archive
python3 tools/run_tests.py test_remote_evidence
python3 tools/run_tests.py test_literature
python3 tools/run_tests.py test_spec_graph
```

## Accept only if

1. The reviewer changes one source and every dependent claim stops standing.
2. No two different objects can end up under one identity.
3. Each gap in the recovered history is recorded as a gap.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- The authoritative research register has not been located, so level L0 is blocked.
- Private references named in the issues were not available.
- 15 of 35 specification rules are not linked to code.
