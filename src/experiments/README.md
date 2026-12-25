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

- No dataset was used and no model was trained. All values in the tests are invented by a formula,
  including those that support the hypothesis. They say nothing about federated learning.
- Times and attempts are the producer's statements. An attempt that is hidden *and* renumbered cannot
  be seen here.
- Predecessor #15 (literature) is not linked yet, because its branch is not in this stack.
- The private research reference R3-03 was not available. Nothing here is based on it.
