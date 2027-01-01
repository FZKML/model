# Synthetic federated adapter study (#262)

```bash
python3 tools/run_tests.py test_federated_adapters
PYTHONPATH=src:tests python3 tests/federated_adapter_support.py
```

A site contributes `B_i A_i` multiplied by `alpha_i / rank_i`. The dense
reference sums these represented updates using normalized example weights.
Stacking scales each block of `B` by both coefficients, concatenates `B`
horizontally and stacks `A` vertically. Multiplying the two blocks gives the
same dense update. The stacked rank bound is the sum of participating ranks.
The shared-factor case can sum the scaled `B` factors with a single fixed `A`.
Independent averaging uses the mean of each side when all ranks agree, so
its product includes cross terms. Heterogeneous ranks leave that arm
inapplicable unless a separate alignment policy is registered.

The 48 seeds include site-specific component distributions, unequal weights,
per-site rank caps, missing clients and zero updates. The synthetic byte
model counts transmitted scalars and the output reports the stacked rank
bound. It excludes transport headers, optimizer state and actual RAM.
The input guard binds the active cohort, exact round, base, target, rank,
shape and bounded integer components before arithmetic starts.

The six sealed matched proposals use the existing experiment registration
schema. They compare centralized and local baselines, FedAvg and FedProx,
and naive, shared-factor and stacking adapter candidates. For a later matched
trial, split each contrast by rank eligibility before evaluation. The naive
and shared arms use an equal rank within every client's cap. The shared arm
also pins one common right factor across clients. The stacking arm keeps the
heterogeneous-rank stratum and its separate rank and resource limits.

The primary endpoint is held-out error against the preregistered noninferiority
margin. Each site and subgroup reports the same endpoint and its denominator.
Record retained general capability accuracy on a separate fixed suite,
rounds to the registered loss threshold, payload bytes and peak resident
memory. A missed threshold or failed attempt remains in the ledger. Reuse
#241 to assess fresh split membership and #31 to pin the runner, seed,
inputs and output bytes. These proposals have no approval and no learning
results. Independent acceptance remains `NOT_OBTAINED`.

S24's future runner would bind site, round, base, target, rank, weight, scaling
and input lineage before sending a represented update. S29's aggregation
interface would need a versioned encoding and checked public shape, scale,
weight and resource budget. An elementwise sum of compatible dense updates
can implement the mathematical aggregate. Sending separately averaged factors
would change it. Selecting an approved encoding, confidentiality profile and
observer/accounting evidence belongs to #261 and #28. No cryptographic
protocol, model load, or training runner executes in this fixture.
