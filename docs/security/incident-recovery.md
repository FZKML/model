# Incident recovery

**Status** Proposed (#5). Roles below are roles, not appointments. No one has been appointed.

## Stop when any of these is true

- Content from any plane seems to have caused an action.
- A worker, key, reviewer or provider may be compromised, or a revoked one is still accepted.
- A digest, lineage or epoch check fails on stored state.
- Data crossed an edge above its class, or an unlisted edge.
- Two receipts for the same action disagree.

If unsure, stop. Any enrolled person may stop the system. Only an uninvolved policy owner may resume it.

## Order of work

States cannot be skipped. `trust_boundary.Incidents` enforces the order.

| Step | State | Do | Accountable role |
|---|---|---|---|
| 1 | `STOPPED` | Close the gate. Every request is denied from this moment. | Whoever notices |
| 2 | `ISOLATED` | Revoke affected principals, keys and the keys' owners, who need a new enrolment. Advance the policy epoch, which voids all earlier capabilities. Rotate credentials at their provider too. | Security owner |
| 3 | `PRESERVED` | Copy ledgers, receipts and worker state to private storage before cleaning. Record digests only. | Security owner |
| 4 | `RESTORED` | Choose a checkpoint from before the incident. Restore it only if its digest matches. Its epoch is raised to the current floor. | Operator |
| 5 | `REAUTHORIZED` | A policy owner not connected to an affected principal approves the exact incident revision. | Policy owner |

After step 5, issue new capabilities. Old ones stay void. Reporting the same incident again, open or
closed, stops the system and starts at step 1.

The store remembers who controlled each principal ever enrolled. Leaving a revoked worker out after a
restart does not let its controller approve the recovery.

**Never restore the governance store from a backup as part of this.** It holds the revocations.

## Checklist

- [ ] Gate denies a harmless test request with `stopped`
- [ ] Every affected principal and key is listed and revoked, at the provider as well
- [ ] Evidence is stored privately and its digests recorded; nothing private is in GitHub
- [ ] Derived copies of poisoned or disclosed data are listed and removed (#18)
- [ ] Checkpoint digest matches, and it predates the incident
- [ ] Revoked principals are still refused after the restore
- [ ] Results that depended on affected inputs are marked void
- [ ] An uninvolved policy owner approved resuming
- [ ] Anyone whose data was disclosed has been told, as the owner decides

## Tabletop results

Run with synthetic actors in `tests/test_trust_boundary.py`.

| Scenario | Stops at | Before |
|---|---|---|
| Instruction inside a paper | `unauthenticated` or an earlier refusal | Any action |
| Revoked reviewer | `revoked` | Approval counts |
| Compromised worker | `stopped`, then `revoked` | Any further use |
| Stale restore | `revoked` or `stale_restore` | Any read or action |

An independent person has not run these exercises.
