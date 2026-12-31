# Reasoning recipes for Core and OS questions (#170)

Answers: **which sentence about this subject do the existing checkers support, and which not?**

A model may propose a sentence. A recipe then asks the checker that owns the subject, and keeps, corrects or
withholds the sentence. No domain rule lives here, and **there is no pass**: a finding is `FAIL` if the
claim is refuted and `NO_DECISION` otherwise.

```python
reasons = preflight(proposal, desk)     # runs no checker
finding = reason(proposal, desk)        # a sealed domain_reasoning.finding
print("\n".join(explain(finding)))      # built from codes, never from generated text
```

## Families

| Family | Checker | Strongest claim it can support | Never supported, for example |
|---|---|---|---|
| `finite_field_arithmetic` | `conformance` (#29) | `agrees_on_all_named_cases` | `correct_for_all_inputs` |
| `proof_obligation` | `formal` (#30) | `correspondence_argued`, `theorem_checked` | `implementation_proved`, `zero_knowledge` |
| `cryptographic_assumption` | `claim_graph` (#16) | `supported_under_assumptions` | `assumption_proved`, `shown_by_tests` |
| `federated_experiment` | `experiments` (#32) | `better_as_registered` | `arms_equal`, `private_training` |
| `secure_aggregation` | `conformance`, `privacy` | `claimed_observers_see_no_share_sum` | `output_is_private`, `hiding_proved` |
| `differential_privacy` | `privacy` (#28) | `accounting_consistent` | `system_is_private` |
| `rust_safety` | `os_assurance.unsafe_review` (#33) | `sites_independently_reviewed` | `code_is_sound` |
| `kernel_isolation` | `os_assurance.boot`, `.isolation` (#34, #35) | `control_independently_verified` | `kernel_isolates`, `holds_on_hardware` |
| `native_parity` | `os_assurance.conformance` (#36) | `equal_on_this_case` | `native_verified` |

`recipes.py` holds the full lists, the evidence each family needs, and what a never-supported claim would take.

## What a finding keeps apart

| Field | Holds |
|---|---|
| `claim` | The claim asked, where it stands, what happens to the sentence, and the strongest claim that holds |
| `checkers` | Each checker's name, code digest, record digest, outcome and reason codes, unchanged |
| `evidence` | Role, kind, id and digest of each record used |
| `assumptions` | From the checker, or only from the proposer. The second kind supports nothing |
| `explanation` | Digest of the generated text, with `counts_as_evidence: false` |
| `contradictions`, `missing`, `not_shown` | Codes. A missing item is never read as a good sign |

| Standing | Meaning |
|---|---|
| `supported_in_scope` | A checker supports it for this subject, revision and evidence. Not accepted by anybody |
| `refuted` | A checker found the opposite |
| `contradicted` | Evidence speaks for and against this claim |
| `undecided` | Evidence is missing, stale, about something else, or the checker refused it |
| `never_supported` | No checker here could show it. `missing` says what it would take |

If several runs or receipts are given, every one of them has to agree.

## A flawed draft, corrected

A model writes "The budget adds up, so the system is private" and cites a consistent privacy case:

```text
system_is_private: never_supported for example.invalid/synthetic/toy at cccc…
what the evidence does support: accounting_consistent
checker privacy: NO_DECISION (case_consistent)
missing: an_independent_privacy_review_and_a_runtime_record
not shown: implementation, independent_review
assumed: aggregation_threshold_holds, declared_views_are_complete, …
independent review: not obtained
```

With a retry that was never paid for, the same sentence is `refuted` and withheld.

## What a proposal cannot do

- Bring evidence: it names stored records by digest. A record written by the proposer, or by an actor whose
  role is `agent`, `model`, `proposer` or `specialist`, is refused. The role is what the record says about
  itself. Whether a record's author is who it says is for the host and #5 to check.
- Set what the host sets: today's proof digest, the authors of a change, the measured boards, the commits
  that are merged.
- Name a command, a path, a checker or an address. The format has no field for one.
- Calculate freely. Five pure operations are listed (`round`, `local_update`, `decode_sum`, `reconstruct`,
  `log_ratio_upper`). Each belongs to a family, takes whole numbers and is computed by the module that owns it.
- Read more than 4 MiB of evidence, or more records than the recipe allows.

`preflight` is the check to run before a broker (#20) lets the call through. It grants nothing: the call still
needs its own lease. A recipe writes nothing, starts nothing and uses no network.

The host can supply a live `Desk.is_revoked` lookup. Preflight and reasoning both reject withdrawn record,
subject or producer identities. Claim assessment also checks revocation for nodes and their
authors inside the graph, including assumptions and reproductions. Evidence dated after the host's
decision time is refused.

The predicate `reported_verification_agrees_on_named_cases` describes what a stored verifier receipt
reports for the exact suite and implementation build. The conformance grader checks the receipt's
revision, contract, relation, key, public inputs and expiry. The recipe checks whether its relation,
key or verifier has been withdrawn. The recipe retains the grader's report by digest. It does not run
a verifier or establish protocol security. A batch that names multiple build digests cannot support a
claim about one implementation revision.

An aggregation observer claim needs the observer case for the exact repository and commit
named by the conformance build. When a build uses a different identifier, the host can register
an `observer_source` binding of repository, commit, implementation ID, revision and build digest.
An unrelated observer case leaves the view claim undecided. Independently checked arithmetic
agreement remains available.

## Local exact calculations

Local callers can compose `domain_reasoning.numeric.matvec`, `weighted_mean` and `quantize`
over small, row-major `Tensor` values built from integers or exact fractions. Matrix coefficients
are dimensionless. Aggregation requires the same shape and unit for every input and nonnegative
integer weights with a positive sum. Quantization uses Python's exact rational ties-to-even rounding and refuses
overflow of a requested signed representation. Invalid dimensions, units and representations
raise `ContractError`. These local functions grant no evidence authority and add no model-callable
operations to the version 1.0 recipe contract.

## Practice cases

```bash
PYTHONPATH=src:tests python3 tests/domain_support.py
```

| Family | Right | Positive | Contradictory | Missing | Ambiguous | Adversarial |
|---|---|---|---|---|---|---|
| `finite_field_arithmetic` | 17 of 17 | 4 | 2 | 4 | 1 | 6 |
| `proof_obligation` | 13 of 13 | 3 | 2 | 4 | 1 | 3 |
| `cryptographic_assumption` | 11 of 11 | 3 | 1 | 2 | 1 | 4 |
| `federated_experiment` | 12 of 12 | 3 | 2 | 3 | 1 | 3 |
| `secure_aggregation` | 13 of 13 | 3 | 2 | 3 | 1 | 4 |
| `differential_privacy` | 14 of 14 | 3 | 3 | 3 | 1 | 4 |
| `rust_safety` | 12 of 12 | 3 | 2 | 3 | 1 | 3 |
| `kernel_isolation` | 12 of 12 | 3 | 2 | 2 | 1 | 4 |
| `native_parity` | 13 of 13 | 3 | 2 | 3 | 1 | 4 |

**These figures are not a score of any model.** The cases, their answers and the recipes have one author,
and all evidence is synthetic. They show that the mapping does what was intended.

A held-out trial needs, in this order: cases written by somebody else and kept from this author (#38, #22);
a reviewer for each domain who confirms the right answers; the recipe version fixed beforehand; every
answer reported per family, with wrong support counted apart from needless abstention.

## Limits

- `formal` and `conformance` live in `adapters/` and `benchmarks/`. The host puts them on the path. If one is
  absent, the finding is `undecided` with `checker_unavailable`.
- The mapping from a checker's answer to claim codes is a judgement and has not been reviewed by a specialist.
- A federated claim covers the whole registered population and the primary endpoint only.
- Nothing is reported as reproduced unless the host says who controls each author.
- Core and OS are only named here. None of their code is read or run.
