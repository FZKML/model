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
Recorded controller history counts on both sides. A newly recorded affiliation can make an approval
ineligible or reopen a conflict withdrawal or dissent resolution.

## Procedure

1. The owner appoints a reviewer: domains, proof of competence for each, start and end, and the repositories
   and paths the appointment is for. The owner cannot appoint someone under their own controller as independent.
2. A coordinator opens a request: base and head commit, diff digest, paths, authors, evidence. Paths
   decide the least set of domains (`src/reviewer/domains.json`). An unlisted path is refused.
   Whoever opens the request cannot review it, and nor can their side.
3. Each reviewer declares conflicts, names the changed paths they read, then decides `PASS`, `FAIL` or `NO_DECISION` to abstain. Someone with
   a conflict may only abstain. Only an owner on neither side may lift a recorded conflict, and its record
   always names the same two people.
4. The register judges the request again each time it is asked.

If the path map adds required coverage, the old request returns `request_domain_missing`.
Open a new request for the same exact subject with the expanded coverage.

## Specialist review packets

`Register.packet(review, now, evidence=…, tests=…, assumptions=…)` verifies the current authenticated
request and returns a sealed `reviewer.packet`. It includes the repository, base, head, diff digest,
requested paths, required domains and evidence digests. A list of assumption codes captures unresolved
questions. Supply a mapping from test IDs to requested producer receipt digests, with `None` for tests
without a receipt. A clean receipt from the pinned head supplies exit counts and output digests.
Dirty, mismatched and unavailable receipts have explicit statuses. The packet carries no command
bodies or raw output. It grants authority `NONE` and keeps independent acceptance `NOT_OBTAINED`.

The specialty catalog maps each topic to existing review domains. An appointment and every decision
still use the domain IDs directly.

| Specialty | Domains |
|---|---|
| Programming | `software` |
| Cryptography | `cryptography` |
| Zero-knowledge proofs | `arithmetic`, `cryptography` |
| Machine learning | `evaluation`, `machine_learning` |
| Aggregation | `arithmetic`, `machine_learning` |
| Privacy | `privacy` |
| Rust | `rust_unsafe`, `software` |
| Native systems | `hardware`, `kernel`, `rust_unsafe` |
| Supply-chain security | `ci_security`, `provenance` |

## Outcome

| Situation | Outcome | Reason |
|---|---|---|
| Every domain approved, no dissent | `PASS` | `independently_reviewed` |
| A domain rejected and approved by nobody | `FAIL` | `independently_rejected`, goes to the owner |
| Approved and rejected | `NO_DECISION` | `contested`, goes to the owner |
| A domain with no approval | `NO_DECISION` | `domain_uncovered` |
| A domain where some path was read by nobody | `NO_DECISION` | `paths_uncovered`, with the paths |
| Evidence that was replaced or withdrawn since | `NO_DECISION` | `evidence_superseded`. A rejection stands |

A dissent stays even if its author is later revoked, and a revoked change of mind brings it back. An owner independent of the authors can close it,
which does not approve anything. A reviewer can replace their own decision.

What stops a decision from counting:

| Reason | Cause |
|---|---|
| `self_review` | Reviewer and an author share a controller |
| `stale_review` | Force-push, new diff or changed scope since the decision |
| `conflict_declared`, `conflict_undisclosed` | A declared conflict, or one on record that was not declared |
| `not_appointed`, `appointment_revoked`, `appointment_expired`, `appointment_unsupported` | No current appointment. The last one means whoever made it lost their authority |
| `outside_appointment`, `scope_not_stated`, `path_not_requested` | The appointment is not for this path, names no place, or the path is not in the request |
| `reviewer_is_coordinator` | The reviewer's side chose the paths and the evidence |
| `capacity_mismatch`, `domain_not_held`, `evidence_not_reviewed` | Claimed more than the appointment or reading supports |
| `revoked`, `review_expired`, `stale_policy_epoch` | Withdrawn or out of date |

## Roles held by one side

`separation` in the result says whether an author's side also appointed a counted reviewer or opened the
request. Neither blocks: with one maintainer both are likely. Whoever relies on the review has to weigh it,
and the owner can decide to make it a rule.

## Evidence that was replaced

A coordinator records it with `Register.supersede`. It cannot be taken back, and it still counts if the
coordinator is revoked later. New evidence needs a new request, and every reviewer looks again.

## Privacy

Appointments, conflicts and decisions are private records in the governance store. `reviewer.status` is
the public view: domains and `FILLED` or `UNFILLED`, with no field for a name.

## Unfilled roles

All thirteen: `arithmetic`, `ci_security`, `cryptography`, `evaluation`, `governance`, `hardware`,
`kernel`, `machine_learning`, `privacy`, `provenance`, `rights`, `rust_unsafe`, `software`.

Each has a [packet](packets/README.md): the question, revision, expertise, evidence, commands, acceptance
conditions and known limits. What only the owner can decide: [owner decisions](owner-decisions.md).

A role is `FILLED` only when current appointments reach every mapped path of its domain.

## For other modules

- `Register.assess(review, now)` reads only. The verifier (#24) uses it.
- `Register.qualified(reviewer, domain, now)` answers the check in the memory store (#18). It says the
  person is appointed, not that they are independent of an author.
- `Register.qualified_for(reviewer, domain, authors, now)` also refuses a reviewer on an author's side or with
  a recorded conflict. Use it wherever the authors are known.
- Give both `repository` and `paths` where you know them. Without them, the appointment may be for another place.
- Core and OS have no path map here. Pass one to `Register(authority, maps=…)`; their owners decide it.

## Limits

- Controllers, authors and competence are what the owner recorded. The code cannot tell that two names
  are one person, or that an AI system was enrolled as a human.
- HMAC stands in for signatures (#5).
- A dissent follows one commit and diff. After a change the reviewer has to look again.
- Appointments survive a new policy epoch. Decisions do not.
