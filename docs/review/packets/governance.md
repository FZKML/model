# Review packet: governance

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Do the rules for authority, capabilities, review, verdicts and qualification hold together, so that no single person, session or key can produce a result that reads as independently accepted?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |

A review covers these commits only.

## Scope in this repository

- `AGENTS.md`
- `CONTRIBUTING.md`
- `SECURITY.md`
- `docs/adr/`
- `docs/qualification/`
- `docs/review/`
- `docs/security/`
- `schemas/common/`
- `schemas/readiness/`
- `schemas/reviewer/`
- `schemas/trust/`
- `schemas/verdict/`
- `specs/`
- `src/broker/`
- `src/engineering_query/`
- `src/fzkml_common/`
- `src/intake/`
- `src/memory/`
- `src/patches/`
- `src/programme_status/`
- `src/readiness/`
- `src/retrieval/`
- `src/reviewer/`
- `src/semantic_retrieval/`
- `src/task_pipeline/`
- `src/trust_boundary/`
- `src/verifier/`

## Expertise needed

Authorization design, separation of duties, audit evidence. Preferably experience with safety or security certification.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `docs/security/threat-model.md` | assets, parties, assumptions |
| model | `src/trust_boundary/authority.py` | who said what |
| model | `src/reviewer/register.py` | who may accept what |
| model | `src/verifier/verifier.py` | how a verdict is reached |
| model | `src/readiness/ledger.py` | what a level needs |
| model | `src/broker/broker.py` | how a task gets authority |
| model | `src/fzkml_common/envelope.py` | what a digest covers |
| model | `docs/adr/0001-boundaries.md` | decisions behind the boundaries |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_trust_boundary
python3 tools/run_tests.py test_reviewer
python3 tools/run_tests.py test_verifier
python3 tools/run_tests.py test_readiness
python3 tools/run_tests.py test_broker
python3 tools/run_tests.py test_common
```

## Accept only if

1. The reviewer tried to obtain a `PASS` as one controller holding every other role, and could not.
2. Every revocation the threat model names stops a result that already exists.
3. A reader can see when one controller holds several roles, or its absence is a finding.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- HMAC keys stand in for signatures, and one process holds all of them.
- The code cannot tell that two names are one person.
- The time comes from the caller.
- All of this code was written by sessions of one person.
- #117 and #122, merged after this commit, tighten scope, coverage and separation. This packet does not cover them:
  ask for a request on a later commit to include them.
