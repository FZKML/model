# Qualification ledger, L0 to L5 (#43)

Answers one question: does this level stand **right now**, for this product, domain and pair of commits? Code:
`src/readiness/`. Schemas: `schemas/readiness/`.

## Status today

**L0 is blocked and L1 to L5 are unqualified, for Core and OS, in all 13 domains.** Nothing here grants
authority.

| Level | Name | State | What it needs |
|---|---|---|---|
| L0 | Research Intelligence | **Blocked** | The authoritative research register, which has not been located (#4). Also reconciled history, source identity, rights and trust boundaries |
| L1 | Repository-aware assistant | Unqualified | Repository index, cited retrieval, invalidation, supervised comprehension score |
| L2 | Supervised software engineer | Unqualified | Supervised scorecard, human approval, worker isolation, every one of the twelve CI controls |
| L3 | Independent specialist engineer | Unqualified | Independent scorecard, specialist evidence, independent reproduction |
| L4 | Autonomous engineering team | Unqualified | Conflict handling, incident rehearsal, release traceability |
| L5 | Continuously improving engineering system | Unqualified | Improvement on fresh tasks, repeated, and a rollback rehearsal |

[`criteria.json`](../../src/readiness/criteria.json) lists each requirement with its issues. The L0 block is
part of that file: no claim for L0 is accepted until a reviewed change removes it. Closing an issue
qualifies nothing.

## What makes a level stand

All of these, checked again at every question:

1. An owner signed a claim for this product, domain, level, these exact commits and the requirements as they are now. If
   a requirement changes later, the claims on its level lapse with `criteria_changed`.
2. Each requirement has its own passing verdict (#24), made for this product and domain.
3. A verdict about a score has exactly one scorecard (#38) among its artifacts, for this product, and it says
   `MET`: repository comprehension for L1, all supervised metrics for L2, all independent ones for L3. The three
   critical gates must be `MET` too. The bytes are read again at every question.
4. The verdict about CI controls has exactly one control matrix (#27) for this commit among its artifacts, and all
   twelve controls in it are `PASSED`, one by one. `NOT_ASSESSED` counts as not passed.
5. **Each verdict has exactly one observation of the real system.** See the next section.
6. What it was shown on is still in use: the same machine, the same model.
7. An independent review (#6) in this domain covers exactly those verdicts. The owner shares no controller
   with the authors or with the reviewers who counted, and those reviewers share none with whoever produced,
   collected or verified the evidence.
8. Nothing has expired, been revoked or been superseded.
9. Every level below stands too.

A claim must state its baseline, change set, residual risks, regression trigger and expiry.

`requirements()` lists all 22 with what the newest verdict says: `satisfied`, `no_verdict`, or the reason it does
not count. It is a list of work. It leaves out open events, the owner's claim and the review of the whole.

## No level advances on synthetic evidence

Everything tested in this repository so far uses invented data. That shows the code works. It never shows that a
level is reached. So each verdict must name a `readiness.observation` record among its artifacts:

| Field | Meaning |
|---|---|
| `scope`, `commit` | Exactly this product, domain, requirement and commit |
| `basis` | `operational`, `emulated` or `synthetic`. Only `operational` can count |
| `sources` | Digests of the raw material. Each one must be an artifact of the same verdict and still readable |
| `platform` | The machine and the model it was observed on |

| Refused with | When |
|---|---|
| `synthetic_evidence_only` | The basis is not `operational`, or **any** source says that it is invented: `synthetic: true`, a practice run, a mock worker, model, host or comparison arm at any depth, purpose `synthetic_test`, or an id starting with `synthetic:` or `practice:` |
| `observation_missing`, `observation_ambiguous` | There is none, or more than one |
| `observation_out_of_scope` | It is about another requirement, product, domain or commit |
| `observation_incomplete` | A source cannot be read, or the scorecard or control matrix is not among the sources |

**Some kinds never count, whatever they are called:** practice reports, evaluation plans, specialization records, replayed trials, and results on
exposed tasks. The answers of the 50 historical tasks are public, so passing them shows no improvement on fresh ones.

Real and invented sources together do not count either. Keep the tests in a separate verdict.

## The machine and the model

`status()`, `require()` and `requirements()` take the `platform` in use now:

- `hardware`: the payload digest of the `worker.host` description, which covers firmware, kernel, hypervisor and
  guest image (#22).
- `model`: `build_digest` of the model manifest, which covers weights, tokenizer, quantizer, adapter and runtime (#11).

[`criteria.json`](../../src/readiness/criteria.json) says with `binds` which requirements depend on which. If one
changes, those levels lapse at once with `hardware_changed` or `model_changed`, and so does everything above. Nobody
has to report it. Not saying what is in use gives `hardware_unknown` or `model_unknown`, never the benefit of the doubt.

## States

| State | Meaning |
|---|---|
| `BLOCKED` | The criteria name an unsolved obstacle |
| `UNQUALIFIED` | Nobody has claimed it |
| `QUALIFIED` | It stands now |
| `LAPSED` | It was claimed, and something under it no longer holds. The reason is given |
| `FROZEN` | An unresolved event, or a global stop |

## When something goes wrong

| Event | Freezes |
|---|---|
| `unauthorized_action` | Level 2 and up, or lower if reported lower |
| `critical_regression` | The reported level and up |
| `evidence_withdrawn` | The reported level and up, and every level anywhere that relied on that evidence |

- **Freezing is quick.** One monitor can do it, and it works at once.
- **Thawing is slow.** An owner resolves the event with an independent review of it.
- **Thawing restores nothing.** Each affected level needs a new claim that names the event. Evidence withdrawn
  once never counts again, so that claim needs a new verdict.
- Model arms listed in the event leave service: `isolated()` feeds `routing.route(reverted=…)` (#39).
- `regressions()` compares two scorecards and says what got worse. A lost measurement counts, and so does a
  category whose score falls below the earlier 95 % lower bound.

- `alarm()` turns that into the event a monitor should sign. It names the lowest level that depends on what fell:
  L1 for comprehension or a critical gate, L2 for another supervised mark, L3 if only an independent mark fell. It
  covers all domains of that product. The other product keeps its levels.

A rollback ends every level above the one named, and an owner may do it at any time. With
`rehearsal: true` it is only recorded.

`control_alarm()` does the same for a control matrix: one control that failed or was not assessed freezes level 2 and
up, for both products.

**Falling back needs nobody.** `effective_level` is worked out again at every question, so a freeze, an expiry or
another machine lowers it at once. Coming back always needs a person.

## Replaying an old checkpoint

Events, claims and revocations live in the governance store (#5), not in the product ledger. A stored
`readiness.status` is a picture, never an authorization. The test
`test_replaying_a_prior_checkpoint_after_a_withdrawal` replays an old status and old claims after a source is
withdrawn, and every affected level stays frozen.

## Limits

- **The requirement list per level is a proposal.** The issue gives one sentence per level. The owner must
  approve the mapping.
- Restoring an old copy of the governance store itself would lose later events. #5 owns that risk.
- A scorecard does not name a commit. The verdict that uses it does.
- `alarm()` and `control_alarm()` report nothing by themselves, and no monitor is appointed.
- **An observation can lie.** The code finds marks of invented data, not data that hides what it is. The producer signs
  for it, the verifier fetches the sources, and the reviewer has to look at them.
- A record without a mark, or a log, cannot show whether it is real. Then only the review stands behind it.
- The platform in use is what the caller states, like the commits. Going back to the earlier machine or model makes the
  old claim stand again if nothing else changed, since the evidence is about exactly that one.
- Which requirement depends on the machine and which on the model is part of the proposal the owner must approve.
- A claim made with schema 1.0.0 names no platform and no criteria, and does not stand (`platform_not_stated`). None was ever made.
- Commits are the ones in use, as the caller states them. The ledger does not look them up.
- Rehearsals so far are synthetic tests, not a real rollback.

### Evidence integrity and repeated improvement

The ledger checks links from the observation through its artifacts, by both
file and record digest. Every evidence-bearing link must be included in the
same verdict. Typed evidence must have a valid envelope. Synthetic markers on
nested records or structured logs disqualify the evidence. Revoking a linked
record's envelope digest also ends its use. A claim-level review may include
supporting material, but it must cover the exact qualification verdicts for
that claim. A claim can acknowledge only events and rollbacks already recorded.

For L5, a fresh-task improvement verdict needs at least one matched routing
plan and result. The repeat verdict needs at least two comparable rounds on
disjoint task identifiers, with the same candidate winning against the same
baseline. Every arm must account for the planned tasks. The paired counts must
agree with the per-arm results and meet the plan's sample size and exact sign
test at its recorded confidence, with at least the scorecard protocol’s 95% confidence.
Ungraded or unrun tasks, unauthorized actions or
critical failures block the comparison. Protocol, host and budgets must match
across rounds. All arms in a round share the same generation settings.
Public cross-domain scorecards and package rehearsal records are ineligible
for progression. Independent evaluators still verify the task sets were
protected and fresh. Neither a routing record nor an improvement verdict
supplies the owner's approval or the separate rollback rehearsal.

A formerly measured critical gate that becomes unassessed or undecided freezes
from L1 when the authorized monitor reports the regression. A chronologically
older scorecard cannot replace a newer operational baseline.
