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
| L2 | Supervised software engineer | Unqualified | Supervised scorecard, human approval, worker isolation, all twelve CI controls |
| L3 | Independent specialist engineer | Unqualified | Independent scorecard, specialist evidence, independent reproduction |
| L4 | Autonomous engineering team | Unqualified | Conflict handling, incident rehearsal, release traceability |
| L5 | Continuously improving engineering system | Unqualified | Improvement on fresh tasks, repeated, and a rollback rehearsal |

[`criteria.json`](../../src/readiness/criteria.json) lists each requirement with its issues. The L0 block is
part of that file: no claim for L0 is accepted until a reviewed change removes it. Closing an issue
qualifies nothing.

## What makes a level stand

All of these, checked again at every question:

1. An owner signed a claim for this product, domain, level and these exact commits.
2. Each requirement has its own passing verdict (#24), made for this product and domain.
3. A verdict about a score has exactly one scorecard (#38) among its artifacts, for this product, and it says
   `MET`: repository comprehension for L1, all supervised metrics for L2, all independent ones for L3. The three
   critical gates must be `MET` too. The bytes are read again at every question.
4. An independent review (#6) in this domain covers exactly those verdicts. The owner shares no controller
   with the authors or with the reviewers who counted.
5. Nothing has expired, been revoked or been superseded.
6. Every level below stands too.

A claim must state its baseline, change set, residual risks, regression trigger and expiry.

`requirements()` lists all 22 with what the newest verdict says: `satisfied`, `no_verdict`, or the reason it does
not count. It is a list of work. It leaves out open events, the owner's claim and the review of the whole.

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
- `alarm()` reports nothing by itself, and no monitor is appointed.
- Commits are the ones in use, as the caller states them. The ledger does not look them up.
- Rehearsals so far are synthetic tests, not a real rollback.
