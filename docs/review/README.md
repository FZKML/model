# Independent review (#6)

Decides whether an exact change was reviewed by qualified people who did not write it. Code:
`src/reviewer/`. Schemas: `schemas/reviewer/`.

**No reviewer has been appointed. Every domain below is unfilled, so nothing in this repository can
qualify today.** The code cannot change that. Only the owner can, by appointing real people.

## Three kinds of review

| Kind | Who | What it counts for |
|---|---|---|
| `independent_approval` | A person appointed for the domain, under another controller than every author | The only kind that decides the outcome |
| `maintainer_review` | A person appointed as maintainer, possibly the author | Recorded separately as `maintainer` |
| `ai_assistance` | Any AI system | Counted, never an approval |

A controller is the person or organization behind a principal. Two sessions, accounts or models run by
one person share it, so they cannot review each other.

## Procedure

1. The owner appoints a reviewer: domains, proof of competence for each, start and end. The owner cannot
   appoint someone under their own controller as independent.
2. A coordinator opens a request: base and head commit, diff digest, paths, authors, evidence. Paths
   decide the least set of domains (`src/reviewer/domains.json`). An unlisted path is refused.
3. Each reviewer declares conflicts, then decides `PASS`, `FAIL` or `NO_DECISION` to abstain. Someone with
   a conflict may only abstain. Only an owner on neither side may lift a recorded conflict, and its record
   always names the same two people.
4. The register judges the request again each time it is asked.

## Outcome

| Situation | Outcome | Reason |
|---|---|---|
| Every domain approved, no dissent | `PASS` | `independently_reviewed` |
| A domain rejected and approved by nobody | `FAIL` | `independently_rejected`, goes to the owner |
| Approved and rejected | `NO_DECISION` | `contested`, goes to the owner |
| A domain with no approval | `NO_DECISION` | `domain_uncovered` |

A dissent stays even if its author is later revoked, and a revoked change of mind brings it back. An owner independent of the authors can close it,
which does not approve anything. A reviewer can replace their own decision.

What stops a decision from counting:

| Reason | Cause |
|---|---|
| `self_review` | Reviewer and an author share a controller |
| `stale_review` | Force-push, new diff or changed scope since the decision |
| `conflict_declared`, `conflict_undisclosed` | A declared conflict, or one on record that was not declared |
| `not_appointed`, `appointment_revoked`, `appointment_expired`, `appointment_unsupported` | No current appointment. The last one means whoever made it lost their authority |
| `capacity_mismatch`, `domain_not_held`, `evidence_not_reviewed` | Claimed more than the appointment or reading supports |
| `revoked`, `review_expired`, `stale_policy_epoch` | Withdrawn or out of date |

## Privacy

Appointments, conflicts and decisions are private records in the governance store. `reviewer.status` is
the public view: domains and `FILLED` or `UNFILLED`, with no field for a name.

## Unfilled roles

All thirteen: `arithmetic`, `ci_security`, `cryptography`, `evaluation`, `governance`, `hardware`,
`kernel`, `machine_learning`, `privacy`, `provenance`, `rights`, `rust_unsafe`, `software`.

## For other modules

- `Register.assess(review, now)` reads only. The verifier (#24) uses it.
- `Register.qualified(reviewer, domain, now)` answers the check in the memory store (#18). It says the
  person is appointed, not that they are independent of an author.
- `Register.qualified_for(reviewer, domain, authors, now)` also refuses a reviewer on an author's side or with
  a recorded conflict. Use it wherever the authors are known.
- Core and OS have no path map here. Pass one to `Register(authority, maps=…)`; their owners decide it.

## Limits

- Controllers, authors and competence are what the owner recorded. The code cannot tell that two names
  are one person, or that an AI system was enrolled as a human.
- HMAC stands in for signatures (#5).
- A dissent follows one commit and diff. After a change the reviewer has to look again.
- Appointments survive a new policy epoch. Decisions do not.
