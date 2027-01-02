# Rights engine (#9)

Answers: **may this principal do this one operation, for this declared purpose, on exactly these
objects, now?** The default is no. The engine applies what a rights reviewer recorded. It does not
interpret licences, and it is not legal advice.

## Operations

Each needs its own grant. None implies another: a grant for `storage` does not allow `rag`, and one for
`rag` does not allow `training`.

`acquisition` · `storage` · `indexing` · `embedding` · `retrieval` · `rag` · `commercial_use` ·
`training` · `fine_tuning` · `redistribution` · `external_inference`

An action that is two of these needs two decisions. Sending retrieved text to an outside model, for
example, needs both `rag` and `external_inference`.

## Records

| Record | Written by | Binds |
|---|---|---|
| `rights.grant` | Authenticated rights reviewer in the governance plane | Exact object, digest, operations, principals, purposes, audience, conditions, proof, dates |
| `rights.request` | Authenticated requester | One operation, declared purpose, audience, accepted conditions, exact sources |
| `rights.decision` | This engine | The request, the grants relied on, conditions, policy epoch, expiry of 15 minutes at most |

A change or withdrawal is a new revision of the same grant. Every grantee of a permit must be enrolled, and
none may ever have shared a controller with its reviewer. Changing employer does not make a reviewer independent.
This is asked again at every decision and use: if the requester comes under the reviewer's controller later, the
permit stops counting.

Grants and source identities live in the governance store. Restoring an old product ledger does not bring
back a withdrawn right.

## Decision order

All sources and all containers above them must permit. If several denials apply, the first below is
reported. The caller is not told which source caused it.

| # | Reason | When |
|---|---|---|
| 1 | `rights_withdrawn` | A permit for this object and operation was withdrawn, even if another remains |
| 2 | `rights_conflicting` | A permit and a prohibition coexist, a grant is disputed, or the source itself is in conflict |
| 3 | `rights_prohibited` | A prohibition is active, or data limited to local processing would leave: external inference, redistribution or a public audience |
| 4 | `rights_unknown` | No grant, unknown object, or a different revision or digest |
| 5 | `rights_not_verified` | Not verified, its reviewer has been revoked, or reviewer and requester have shared a controller |
| 6 | `rights_expired` | Past its end |
| 7 | `rights_not_yet_valid` | Before its start |
| 8 | `principal_not_covered` | The principal is not listed |
| 9 | `purpose_not_covered` | The declared purpose is not listed |
| 10 | `audience_not_covered` | Results would reach a wider audience |
| 11 | `condition_not_accepted` | The requester did not accept every condition |

When all permit, conditions add up and the earliest expiry applies.

**Restrictions inherit, permission does not.** A file in an archive needs its own grant and one for
each archive around it. A prohibition on a repository covers its files.

**Prohibitions are broad.** They hold for everyone, for every purpose and past their dates, until
withdrawn.

**A revision settles only what it names.** Reinstating a withdrawn or disputed permit lifts it for the
operations, principals, purposes and audience in that revision. Everything else the permit once covered stays
denied, even if another grant allows it. A prohibition ends only for the operations that its withdrawal names;
leaving an operation out of a later revision does not lift it. A withdrawal or dispute itself always applies to
everything the permit ever covered.

**A revoked reviewer cannot loosen anything.** If they lifted a prohibition, or reinstated a withdrawn or
disputed grant, the earlier restriction applies again. Restrictions they added stay.

## Using a decision

```python
with engine.using(decision, principal=…, operation="retrieval", identity=…, now=…):
    ...  # the short action that needs the right
```

`using` checks the requester's key again and evaluates everything again, so a cached decision never outlives a change. A withdrawal either
lands first and stops the use, or waits until the body ends.

Callers with a use-site purpose or destination can pass `declared_purpose` and `audience` to both `using` and
`refusals`. The purpose must match the request, and the destination must fit its audience. Legacy callers continue
to use the scope in the authenticated request. A durable source or ancestor tombstone denies all operations even
before the product ledger synchronizes its epoch. Changing a grant affects its own operations and cannot clear that tombstone.

To ask about many decisions at once, for example before ranking:

```python
codes = engine.refusals([(decision, identity), …], principal=…, operation="retrieval", now=…)
```

Each answer is `None`, or the code that `using` would raise. All are for one moment and under one lock. The limit is 512
pairs and 512 sources in their decisions together, about a second. Writers wait that long, and a withdrawal gives up after
ten. Beyond the limit nothing is answered (`batch_too_large`). The answers are
old as soon as they arrive, so the action itself still needs `using`.

## What is shared, and what is never kept

- **No decision is reused.** Every call queries the ledger, the revocations and the policy epoch again.
- **Within one lock**, a parent, a repository or a decision that several sources share is evaluated once. Nobody can
  write in between.
- **Between calls**, the engine remembers which exact bytes passed record verification: at most 4,096 records and 8 MB,
  oldest use out first. A changed record has other bytes and is verified again.

`tests/rights_reference.py` keeps the evaluation without any of this. `tests/rights_scenario.py` compares them.

## Limits

- Lifting a prohibition is not checked for a shared controller, because a prohibition names nobody in particular. It
  allows nothing by itself: a permit from an independent reviewer is still needed.
- A use that has finished is not undone. Removing derived copies after a withdrawal is #18.
- `using` holds the only write lock, so a long body blocks other writers.
- Grants survive a new policy epoch, because they record facts. Decisions do not. If reviewing itself
  was compromised, revoke the reviewer, which voids their grants.
- To restore a withdrawn right, a reviewer records a further active revision of that grant. It must name every
  operation, principal and purpose that should come back.
- Accepting a condition is a promise by the requester. Checking that attribution happened, for example,
  is the calling module's job.
- The time is supplied by the caller.

A source tombstone can identify an immutable source subject or its exact registry
record digest. Both reach dependent sources and existing decisions on the next
live check, even before an epoch has advanced.

Grant admission and decision creation authenticate under the governance lock
used to publish the record. A concurrent key revocation is therefore seen
before admission or serialized after it. A newly submitted active permit
must name the current governance epoch. Reviewers can still record signed
withdrawals and prohibitions while fencing older permission. Storage,
inference, training and export remain separate operations.
