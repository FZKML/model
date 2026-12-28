# Review packet: cryptography

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Do the `pilot-a1` relation, commitments, setup and receipts give the properties Core states, and does the formal evidence adapter accept a proof only for the exact statement claimed?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml | `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` |

A review covers these commits only.

## Scope in this repository

- `adapters/formal/`
- `benchmarks/conformance/`
- `src/domain_reasoning/`

## Expertise needed

Groth16 and R1CS, finite fields, Rust cryptography and protocol composition. For the adapter: Lean, Isabelle, SMT or Verus.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| fzkml | `reviews/fzk-r069-v4/README.md` | Core's own packet: nine questions with starting points, at `4d7fb55c` |
| fzkml | `specifications/protocol-v1.md` | observers and trust |
| fzkml | `crates/fzkml-core/src/aggregation/crypto.rs` | constraints, commitments, setup |
| fzkml | `crates/fzkml-core/src/aggregation/envelope.rs` | order of the verifier's checks |
| model | `adapters/formal/judge.py` | what counts as a proof of a claim |
| model | `benchmarks/conformance/suite.py` | field and encoding cases |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_formal
python3 tools/run_tests.py test_conformance
# In a clean Core checkout. This runs real proofs, which no session for this repository has done:
./scripts/validate-aggregation
```

## Accept only if

1. Each of the nine questions is answered: confirmed, refuted or not decided, with reasons.
2. A verifier vector exists for a wrong credential, a wrong signature and a wrong proof, and each is refused.
3. The adapter refuses a proof of another statement, with an axiom that is not allowed, or with a hole.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- Core's published verifier vectors have no case that a credential, signature or proof check refuses.
- One operator generated the setup. Whoever ran it could forge proofs.
- The adapter's input shapes were not taken from installed tools.
- Core's packet pins an older commit than this one. Read the changes between them.
