# Task broker (#20)

Answers: **may this agent do this one thing, for this task, right now?** It also makes sure that only
one agent can write to any path. The broker decides. It runs nothing and has no merge, push, release,
key or reviewer operation.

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
| `ACTIVE` | `REVOKED` | Something it rests on was revoked, new policy epoch, or parent ended | revoked |

An ended lease never becomes active again. Expiry, revocation and a new epoch count at once, even
before `sweep` writes the state down. The revocation epoch is the envelope's `policy_epoch`.

A lease rests on: the agent, the issuer, every key used to ask for it, grant it or act on it, and the
digests of proposal, request, capability and lease. A pending lease left by a crash still keeps other writers
out until it expires or is cancelled.

## Rules

- **One writer.** Two write leases in one repository may not overlap. The comparison ignores case and
  Unicode form, because some file systems do. Granting access is exact and case-sensitive.
- **Base.** Writing requires the repository's current commit, checked at the grant, at each action and when its decision is redeemed.
  Reading an older commit is allowed.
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
| `stale_base` | The repository moved on |
| `budget_exhausted` | The budget cannot cover the action; the lease ends |
| `exceeds_parent` | A child asks for more than its parent has |
| `duties_not_separate` | The same controller is on the other side of a review |
| `lease_ended`, `lease_expired`, `revoked`, `stale_policy_epoch`, `stopped` | No longer in force |

## Limits

- The broker confines nothing. A worker (#21) must enforce what a lease says.
- An executor that has already redeemed a decision keeps running until it next calls `require_live`.
- Actions are charged their full ceiling. There are no refunds.
- Duties are compared per task name. Whoever issues the capability must check that name.
- The caller supplies the time and the current commit. Deployment needs a trusted source for both.
- One SQLite store on one host. Keys are the synthetic HMAC keys of #5.
