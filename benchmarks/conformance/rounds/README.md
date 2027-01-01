# Synthetic aggregation round conformance

The round replay checks versioned lifecycle evidence and exact weighted arithmetic for synthetic fixtures. It accepts a sealed `aggregation_round.transcript` and returns a sealed `aggregation_round.assessment`. A caller supplies the expected context digest, live policy epoch and assessment time. The input and result formats are in [schemas/aggregation_round](../../../schemas/aggregation_round).

## Version boundaries

The Core reference commit is `be58dabcccb14a24127929b767bc0741550e29b1`. Profile metadata binds the revision, path and SHA-256 digest of the published specification. `protocol_profile(version, spec_bytes=...)` can check the original bytes offline.

| Profile | Scope |
| --- | --- |
| [Core v1](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/aggregation-v1.json) | Historical evidence has a v1 scope. The numerical workload is a single scale-16 full-state scalar per client. The fixture accepts the two epochs identified as historical v1 epochs. |
| [Core v2](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/aggregation-v2.json) | The same scalar arithmetic uses versioned state and context. This profile pins the documented v2 epochs 3 and 4, requires the parent-release reference for successors, and refuses a completed model outside the next-parent range of `[-32, 32]`. |
| [Core v3 candidate](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/aggregation-v3-candidate.json) | Inspectable specification pin. The proposal adds schema and roster-snapshot bindings and correction lineage. The replay refuses all v3 candidate transitions. |
| `synthetic-dense-round-v1` | Toy profile with two to eight clients and bounded row-major dense adapter values. Its shape, scale, encoding, base model, target and maximum weight are explicit. The toy threshold exercises lifecycle metadata without establishing a protocol for these vectors. |

The Core scope follows the pinned [context and contribution definitions](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/src/aggregation/mod.rs), [roles and accepted set](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/src/aggregation/roles.rs), [durable lifecycle](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/src/aggregation/durable.rs), [receipt verifier](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/src/aggregation/receipt.rs), and [v3 candidate context](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/src/aggregation/context_v3.rs). Core performs authenticated admission and verification, maintains durable disclosure state and supports idempotent redelivery. This replay treats each transcript entry as a single observed transition. Repeating an entry is refused. Fixture digests are computed through the Model record contract and have their own format.

## Transitions and exact arithmetic

- Open a collecting round with the pinned roster. An enrollment references its exact eligibility evidence. An admission supplies one synthetic full-state scalar or dense vector, a commitment reference, a local-check report and one scoped availability receipt per recipient. Clients, weights, model, representation and deadlines are checked before accepting the event.
- Freeze only when the full roster has contributed. A pre-freeze dropout aborts the fixture. A later client dropout is refused. After freeze, one missing recipient can be tolerated. When fewer than two can still supply recorded responses, the fixture aborts.
- Reserve a possible disclosure against the exact frozen set before recording recipient reports. Two distinct scoped reports are required before computing and checking the output. An abort retains possible-disclosure status after reservation.
- A release report pins the exact completed result and a separate recorded policy receipt. A recorded report carries no proof of actual authority. The assessment uses `NO_DECISION` even on a complete matched replay.

The exact oracle computes each coordinate as a rational weighted sum divided by the total weight, then rounds once to nearest even in the declared integer scale. Quantization, vector dimensions, participant counts and configured bounds are checked before interpreting results. The Core scalar profile includes the existing #29 golden case with values 10, 10 and 6 and weights 1, 2 and 1, yielding 9.

For the #262 [federated adapter study](../../../tests/federated_adapters.md), an eligible toy input represents each site's dense `(alpha/rank) B A` at a common scale. The reference checks this path with two heterogeneous ranks against the existing S11 oracle. An independently averaged pair of factors can change the represented update. Factor transport, stacked payloads, and Core execution for dense adapters remain outside the profiles. [Research context on quantized aggregation](https://research.google/pubs/federated-learning-with-autotuned-communication-efficient-secure-aggregation/)

Local-update validity, participant confidentiality, proof validity, release authorization and learning quality remain `NOT_ASSESSED`. The round assessor consumes no credentials, proofs or shares. Any stronger interpretation belongs to separately reviewed evidence such as #28 for observer and release accounting, and #260 for a precisely scoped proof statement. Independent acceptance remains `NOT_OBTAINED`. [Secure aggregation research context](https://research.google/pubs/practical-secure-aggregation-for-privacy-preserving-machine-learning/)

## Run offline

```sh
python3 tools/run_tests.py test_aggregation_round test_conformance_aggregation test_federated_adapters test_privacy
PYTHONPATH=src:benchmarks python3 -m conformance.rounds.synthetic > /tmp/round-replay.json
PYTHONPATH=src:benchmarks python3 -m conformance.rounds.synthetic --measure > /tmp/round-local-replay.json
python3 tools/check.py
```

The reproducible report covers 125 transitions, prefixes and rejection scenarios across historical v1, Core v2 and the toy profile, with inactive and unknown versions refused. The measured report adds local Python wall time and process high-water RSS. Those values cover synthetic record processing and exact arithmetic.
