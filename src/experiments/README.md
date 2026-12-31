# Matched federated experiments (#32)

Answers: **what did this paired experiment show, for whom, and what did not count?**

Version 1.0.0 admits synthetic experiments only. Every sealed card is `NO_DECISION`, and
`learning_validity_review` can only be `NOT_OBTAINED`.

## Order of work

1. **Registration**, before the first run: hypothesis and margin, two arms with all settings, the one
   factor that may differ, sites and missing sites, time windows, non-IID split, participation and
   dropout, aggregation, endpoints, subgroups with thresholds, seeds, attempts, stopping,
   exclusions, budget, limitations, and links to the privacy case (#28) and rerun protocol (#31).
2. **Runs**: one per arm, seed and attempt. A failed run keeps its cost and its client counts.
3. **Card**: `analyse(...)` applies the registered analysis. Values are integers and the interval is a
   paired percentile bootstrap over whole seeds, so every machine gets the same card.
4. **Claim**: `check_claim(...)` tests a sentence against the card.

## Findings

| Finding | Means |
|---|---|
| `supported` | The whole interval lies above the registered margin |
| `not_shown` | It does not. This null result is sealed like any other. It does not show equality |
| `worse` | The whole interval lies on the wrong side |
| `incomplete` | It would be `supported` or `not_shown`, but pairs are missing, an operator aborted a run, attempts were hidden or repeated, or it depends on runs that were withdrawn or excluded |
| `not_estimable` | Fewer complete pairs than registered |
| `none` | The registration is invalid, withdrawn or superseded. The estimates stay visible |

A loss that still shows is always reported as `worse`. If removing runs changed the finding, the card
says `depends_on_removed_runs`, whichever way it changed.

Only the primary endpoint over the whole population gets such a finding. Everything else is
`described`. A subgroup loss beyond its threshold is reported even when it is only not ruled out.

## What is detected

- **Design:** the same records in two splits, training time that reaches the test window, a split that
  can separate one person's records, unmatched settings, different objectives, an unregistered or too
  small subgroup, a site without evaluation. Such a card has no finding.
- **Runs:** training on holdout, another evaluation population, an omitted endpoint, site or subgroup,
  a wrong denominator, a run before registration, an unregistered exclusion or seed, a broken budget.
- **History:** an amendment after results makes the new card `exploratory`. Not supplying the earlier
  registration does too. Withdrawn and superseded work stays in the ledger.
- **Claims:** other sites, times or subgroups, one site from an overall result, a secondary endpoint, a
  hidden subgroup loss, and anything about real people, benefit, adoption, privacy or security.

## Relation to Core's preregistration

Core's `experiments/m0/preregistration-v0.1.md` also pairs by seed, allows two attempts, keeps failed
costs, imputes nothing and uses a paired bootstrap. This module does not replace that tooling. It
covers one contrast of two arms per registration, so Core's four arms need several. Censored time and
exact byte agreement are not endpoints here.

## Synthetic experiments that really run

```bash
PYTHONPATH=src python3 -m experiments.synthetic --check
```

Four invented sites fit one slope by gradient descent, with 12 paired seeds in each of eleven scenarios.
All arithmetic is exact, so every machine must reproduce `expected.json`. Differences are in thousandths
of the endpoint; positive means that the treatment is better.

| Scenario | Finding | Difference, 95 % interval | Pairs | Failed runs |
|---|---|---|---|---|
| Averaging, few noisy records, 1/8 dropout | `supported` | 251 (100 to 422) | 12 of 12 | 0 |
| Averaging, few exact records | `supported` | 87 (4 to 225) | 12 | 0 |
| Averaging, many good records, margin 50 | `not_shown` | 0.4 (0.2 to 0.7) | 12 | 0 |
| Averaging, each site has another rule | `worse` | -7745 (-7982 to -7496) | 12 | 0 |
| Averaging, one site of four differs | `not_shown` | 472 (-196 to 1189) | 12 | 0 |
| A missing site ends the run, 1/60 dropout | `incomplete` | 232 (84 to 421) | 11 | 3 |
| The same, 1/20 dropout | `not_estimable` | none | 3 | 19 |
| Updates sent in steps of 1/256, margin 10 | `supported` as not worse | -0.3 (-1.0 to 0.4) | 12 | 0 |
| Updates sent in steps of 1/2, margin 10 | `worse` | -1363 (-1577 to -1067) | 12 | 0 |
| Recomputation refuses wrong updates, 1/10 faults | `supported` | 36049 (3334 to 72864) | 12 | 0 |
| Work added by recomputation, margin 250 | `worse` | -1000 (-1000 to -1000) | 12 | 0 |

Two predictions failed while these were built. Averaging was expected to give nothing on exact records,
but it converges faster there. On many good records a margin of zero made a gain of 0.0004 `supported`;
the margin of 50 was set after seeing that. So **the scenarios were chosen for their outcome** and show
that the analysis works. They are no evidence about a method.

- **Data:** drawn by `synthetic.py` from the seed. Its digest is a setting of every registration.
- **Participation:** `verified` counts updates that passed the checks an arm has. An arm without a check
  passes every completed one.
- **Verification** here means recomputing with the site's own records. That is an oracle of the toy. It
  is no proof system, and its cost says nothing about proving or verifying in Core.
- **Resources:** bytes and work are counted. Seconds are fixed at 60 per run and were not measured.

An experiment with a real model, dataset or proof needs its own registration, a real approver, an
environment manifest (#31) and an approved isolated worker. None of these exists yet.

## For the learning-validity reviewer

1. Does each registered setting really describe what the arm did? Only names are compared.
2. Is the smallest number of pairs enough? A percentile bootstrap is too narrow for few pairs.
3. Are the subgroup thresholds and the margin meaningful for the endpoint?
4. Do membership digests identify the same person under different record ids? That cannot be seen
   from digests, and two groups that overlap only partly have different digests.
5. Do the exclusions depend on the outcome? The card repeats the analysis with every first result
   put back. It cannot judge the reasons.
6. Several registrations of one question need a correction for multiplicity. None is applied.

## Limits

- No real dataset was used and no real model was trained. Values in the tests come from a formula or from
  the synthetic experiments above, including those that support the hypothesis. They say nothing about federated learning.
- Times and attempts are the producer's statements. An attempt that is hidden *and* renumbered cannot
  be seen here.
- Predecessor #15 (literature) is not linked yet, because its branch is not in this stack.
- The private research reference R3-03 was not available. Nothing here is based on it.

## Opaque membership gate (#241)

Registration 1.1.0 pins the membership revision, the commitment to the
cross-site alias table, and the preprocessing revision. Compare synthetic
cell snapshots with `problems(registration, membership=ledger, at=...)` or
`analyse(..., membership=ledger)`. Each cell supplies every declared row and
binds its site, split, time window and membership commitment. The validation
split uses the registered holdout window. The same canonical person on two
splits is shared membership even when the site IDs and whole-cell digests
differ. A canonical source root follows a sample through preprocessing, so
derivatives of one root cannot appear in different splits. Repeated rows or
roots in the same split are reported separately.

Unresolved alias or root, conflicting lineage, missing site coverage, or an
expired or withdrawn snapshot yields `UNKNOWN`. Previously valid membership
must be supplied again to `check_claim` with the assessment time. Pass the
current ledger after any withdrawal and reanalyse when the registration is
superseded. The sealed overlap record contains the registration digest,
aggregate cell coverage, expiry and reason codes. The card pins its digest.
Neither record contains rows, aliases, people, or source roots. The evidence
says only what the declared synthetic inputs show and grants no use.

Overlap or duplicate rows invalidate interpretation. Unknown membership
withholds a positive finding while retaining estimates, null results and
adverse results. Version 1.0.0 records and the original synthetic fixture
summary remain readable. A historical positive card cannot support a newly
checked positive claim without the versioned membership evidence.

## Matched learning workloads (#32)

```bash
PYTHONPATH=src python3 -m experiments.federated --check
PYTHONPATH=src python3 -m experiments.federated --scenario partial_participation
```

This second runner compares pooled centralized descent, local-only descent,
row-weighted FedAvg and FedProx on an invented two-weight classifier. It
pairs each run by seed, uses the same fixed number of rounds and steps, and
visits the same available training rows under the same dropout and straggler
schedule. The balanced, heterogeneous, partial-participation and blackout
scenarios separate changes to available clients from changes to the chosen
algorithm. Each registration pins the generator, train and holdout inputs,
model initialization, learning rate, proximal penalty, subgroup thresholds,
fixed stopping rule, membership evidence and analysis seed.

Every pair has a versioned card. The report retains round accuracy, subgroup
and site utility, squared loss, example visits, participation, bytes and all
failed attempts. Byte accounting includes one centralized upload per site,
local-only zero transmission, and an upload and download of two weights per
participating federated client. Bytes cover modeled payloads and time is a
round budget. The seeded regression report pins complete output digests and
preserves null, adverse and unestimable findings.

Each nonempty FedAvg or FedProx batch digest commits the scenario, seed, round,
algorithm, parent weights and ordered synthetic site updates with their integer
weights. Empty rounds and non-aggregation arms retain null entries. The digest
covers fixture identity and grants no validation or release authority.

For a later approved PyTorch trial, freeze the device, runtime image and
package lock, dataset rights and split receipts, model initialization,
seeds, dtype, deterministic operator policy, learning rate, local and server
steps, client schedule, retry and stopping rules, thresholds, and withheld
subgroups before execution. Use the same gradient evaluations and available
examples for matched modes. Record actual transferred bytes, wall time and
failed attempts separately. The independent reviewer must approve the fresh
holdout, privacy constraints and reproduction protocol. This project has no
PyTorch dependency or authorization to run that trial. Scope any proposals
using [#28](https://github.com/FZKML/model/issues/28) and [#171](https://github.com/FZKML/model/issues/171).
