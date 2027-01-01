# Task broker (#20)

Answers: **may this agent do this one thing, for this task, right now?** It also makes sure that only
one agent can write to any path. The broker decides. It runs nothing and has no merge, push, release,
key or reviewer operation.

Not independently reviewed. For a reviewer: [review packet](review-packet.md).

## How work is authorized

1. Anyone writes a `task.proposal`: agent, role, repository, exact commit, paths, operations, worker
   profile, budget, expiry. **A proposal grants nothing.**
2. Governance issues a `trust.capability` (#5, crossing `e05`, action `run_task`) for the digest of that
   exact proposal. Changing any field voids it.
3. `Broker.acquire` spends the capability and creates a `task.lease`.
4. For each step the agent signs a `task.action`. `Broker.authorize` answers, and reserves the action's
   whole ceiling from the budget.
5. The gateway, worker runner or patch module calls `Broker.redeem` once. It enforces the ceiling and
   calls `require_live` before each further step.
6. A **tracked** executor (`redeem(…, tracked=True)`) calls `alive` instead, at least every 120 seconds, and
   `settle` once nothing of it runs any more.

Leases are read-only unless the proposal asks for `write` and governance approves that proposal.

## Lease states

| From | To | When | Children |
|---|---|---|---|
| none | `PENDING` | Capability spent, no conflict, receipt not written yet. Permits nothing | |
| `PENDING` | `ACTIVE` | The receipt is written | |
| `ACTIVE` | `RELEASED` | The holder gives it back | revoked |
| `ACTIVE` | `CANCELLED` | Security owner, policy owner or capability issuer orders it | revoked |
| `ACTIVE` | `EXPIRED` | Its time is over | revoked |
| `ACTIVE` | `EXHAUSTED` | An action asked for more than the budget had left | revoked |
| `ACTIVE` | `REVOKED` | Something it rests on was revoked, new policy epoch, parent ended, a tracked executor went silent or used more than its ceiling | revoked |

An ended lease never becomes active again. Expiry, revocation and a new epoch count at once, even
before `sweep` writes the state down. The revocation epoch is the envelope's `policy_epoch`.

A lease rests on: the agent, the issuer, every key used to ask for it, grant it or act on it, and the
digests of proposal, request, capability and lease. A pending lease left by a crash still keeps other writers
out until it expires or is cancelled.

## Executors that crash or stall

A lease that has ended does not prove that its executor has stopped. For tracked executors the broker
keeps the two apart:

| Situation | What happens |
|---|---|
| Silent for more than 120 s | The lease gives nothing from that moment, even without a `sweep`. If the executor wakes up, `alive` refuses it |
| Lease ended, executor not settled | Its paths stay closed to other writers: `writer_draining`. The capability of the one who waits is not spent |
| `settle` | Frees the paths. Accepted whatever happened to the lease, and safe to repeat with the same report |
| Nobody ever settles | The paths stay closed, also after the lease expired. Time does not show that an executor stopped |
| Governance orders `confirm_stopped` | Settles every executor of a lease that already ended, as `interrupted` and stated by `governance`. Frees the paths |
| Reported use above the ceiling | The lease ends with `ceiling_exceeded` |

**To give a task to another agent:** cancel the lease, wait for the settlement, then grant a new lease. Never
settle for an executor, and never order `confirm_stopped`, unless it is known to be stopped. The broker believes both.
`settle` records what the executor says, and whether
its permission was still in force at that moment. A result that arrives after that is not in force.

`Broker.audit(task, now)` writes one receipt for a task: every lease, how it ended, budget and use, decisions
counted by reason, and executors by outcome. It names no path or subject. `receipt_missing` means that
something was taken from a budget and no receipt shows it, for example after a crash or an old backup.
A request that was refused before a lease existed is not in it, because its receipt names no task.

## Rules

- **One writer.** Two write leases in one repository may not overlap. The comparison ignores case and
  Unicode form, because some file systems do. Granting access is exact and case-sensitive.
- **Base.** Writing requires the repository's current commit. The broker checks it at grant, authorization, redemption and every tracked heartbeat. An executor refused with `stale_base` must settle after stopping. Until that is recorded, overlapping writers are still blocked.
  Reading an older commit is allowed.
- **Memory and time of one run.** A proposal of version 1.1.0 can set `per_run`: the most memory and wall time
  a single worker run may ask for. The worker (#21) has to enforce it. Without it only the profile limits a run.
- **Children** need their own capability, stay inside the parent, and spend the parent's budget.
- **Separate duties.** An agent holds exactly one of `specialist`, `review_agent` and
  `evaluation_agent`. People or organizations with a specialist on a task cannot also review it, even
  after the lease ends.
- **Receipts.** Every decision is recorded. A denial names the reason, never the path or subject.

## Main refusals

| Code | Cause |
|---|---|
| `resource_mismatch` | The capability is for another version of the proposal |
| `writer_conflict` | Another live writer overlaps |
| `path_escape` | A path outside the lease, or one that is not in normal form |
| `nonce_replayed`, `capability_replayed`, `proposal_replayed` | Something was used twice |
| `lease_still_held` | `confirm_stopped` for a lease that is still in force. Cancel it first |
| `writer_draining` | The last writer's lease ended, but its executor has not reported that it stopped |
| `executor_stalled` | A tracked executor was silent for too long |
| `already_settled` | An executor goes on, or reports something else, after its report |
| `clock_moved_back` | The time is before the executor's last sign of life |
| `stale_base` | The repository moved on |
| `budget_exhausted` | The budget cannot cover the action; the lease ends |
| `exceeds_parent` | A child asks for more than its parent has |
| `duties_not_separate` | The same controller is on the other side of a review |
| `lease_ended`, `lease_expired`, `revoked`, `stale_policy_epoch`, `stopped` | No longer in force |

## Limits

- The broker confines nothing. A worker (#21) must enforce what a lease says.
- An executor that has already redeemed a decision keeps running until it next calls `require_live` or `alive`.
  If it is not tracked, a lease that expires frees its paths even then, so it must also watch its own clock.
- `confirm_stopped` is a person's word. Nothing here checks it.
- Only tracked executors are noticed when they stop. The worker, patch and gateway modules have to opt in.
- Actions are charged their full ceiling. There are no refunds. Reported use is not a measurement.
- Duties are compared per task name. Whoever issues the capability must check that name.
- The caller supplies the time and the current commit. Deployment needs a trusted source for both.
- One SQLite store on one host. Keys are the synthetic HMAC keys of #5.
