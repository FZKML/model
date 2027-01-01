# Synthetic zkML relation conformance

The three versioned payloads in [schemas/zkml](../../../schemas/zkml) describe a relation, an assessment and a proof-cost workload. They use the shared sealed record envelope. The runner evaluates exact synthetic arithmetic and checks the identity and ordering of inputs in a recorded verifier response. It invokes no prover, verifier, training runtime or model.

## Pinned Core reference

The synthetic fixtures cite FZKML Core at commit `be58dabcccb14a24127929b767bc0741550e29b1`. Source metadata includes a SHA-256 digest of each cited file's bytes.

| Core source | What it establishes for this rehearsal |
| --- | --- |
| [Numeric contract](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/NUMERIC-CONTRACT.md) and [machine-readable contract](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/numeric-contract-v1.json) | The public arithmetic pilot uses scale 16, signed values and nearest-even rounding at declared stages. Its 84-byte wire frame and public-input order apply to that pilot. |
| [Numeric fixture tests](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/tests/numeric_vectors.rs) and [Pilot A1 vectors](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/vectors/pilot-a1/manifest.json) | These record numeric vectors and envelope cases with specific upstream identities. |
| [M5 workloads](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/crates/fzkml-core/src/model_workloads.rs) | Core implements bounded median, inference and training workload relations. This replay covers only the numeric expression for the inference workload and includes the retained `[1, 1, -2, 1, 2] → -2` case. Core binds a commitment and ordered outputs in its public statement. |
| [M0 relation](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/m0/relation-v0.1.md) | Historical tie handling rounds toward positive infinity at ties. Its relation and fixtures have their own scope. |
| [Model evaluation registry](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/specs/models/evaluation-models-v1.json) and [certificate follow-up](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/docs/MODEL-CERTIFICATE-FOLLOWUP.md) | These describe proposed evaluation and follow-up work. Admission and verifier evidence must be established for each relation and revision. |

## Claims and arithmetic

A relation pins the model and revision, a synthetic weight-commitment placeholder, the circuit and assumptions, the verification key and verifier profile, the round, the source revision, and the expected ordered public output. Witness roles and row-major shapes are public metadata. Witness values stay in the local evaluation call. This oracle has no commitment-opening computation, so numerical agreement carries no evidence that a witness belongs to a commitment.

The reference covers these four operations:

- Quantized linear layers accept an input vector, a row-major weight matrix and one bias per row. Products are in scale squared. Each row accumulates aligned bias and products in order, then applies nearest-even rounding once at output.
- Tensor addition requires identical shapes and adds corresponding encoded values. Bounded sum checks every ordered intermediate addition.
- M5 inference uses integer scale 1, weights in `[-4, 4]`, a feature in `[-2, 2]`, two ReLU activations, and a score in `[-64, 64]`.

Quantization accepts an exact rational and returns an encoded integer and absolute error as a rational. Signs, partial sums, products and output limits are checked at their declared stages. A later cancellation cannot rescue an earlier overflow.

The synthetic verifier statement contains the 32 relation-digest bytes, the 32 commitment bytes and the ordered outputs offset by the declared output bound. The conformance contract labels this framing `zkml-fixture-v1`. The two digest sections map to one byte per element and each offset output to a four-byte little-endian integer. The replay compares the resulting ordered unsigned values represented as decimal strings. The fixture framing is specific to this benchmark.

The caller supplies the current policy epoch and a pin for the exact relation, sealed run and artifact digest. The adapter checks the recorded verifier profile, key, revision, receipt lifetime and statement using the existing conformance suite and grader. A changed value or order yields a disagreement. An expired key, mismatched provenance or unpinned receipt is refused. Matching an arithmetic result or receipt leaves the sealed outcome at `NO_DECISION`. Proof validity, model quality, implementation correctness and privacy remain `NOT_ASSESSED`. Independent review remains `NOT_OBTAINED`.

## Cost protocol

The default sealed cost plan reports null measurements. An optional scripted recording binds the statement, artifact, verifier run, execution environment and timing protocol using the existing verification-cost analyzer. It records the artifact byte length and raw verifier samples with nearest-rank p50 and p95. Constraint count, setup, prover time, plain inference time, peak memory and exact maximum quantization error can be supplied as explicitly synthetic fields.

Any later measurement protocol must name the circuit and parameters, setup and artifact identities, host and runtime, batch and input shapes, repetitions, warmup and timing phase boundaries. Use the same input and quantization for plain inference, record setup separately, report peak memory for the named phase, and record which exact reference supplied numerical error. Compare matching workload digests. Cross-system results require a separately defined matched protocol that accounts for different statements, assumptions, included phases and measurement units.

| Research reference | Relevant scope for future comparisons |
| --- | --- |
| [Groth16](https://eprint.iacr.org/2016/260) | Compare a pinned circuit, its preprocessing or setup, artifact size and verification for the exact public statement. |
| [Plookup](https://eprint.iacr.org/2020/315) | Lookup membership is one component of an arithmetic relation. Record table size and the containing protocol before comparing costs. |
| [zkLLM](https://arxiv.org/abs/2404.16109) | Specialized lookup and attention work reports results tied to its operations, model, implementation and hardware. Replaying a narrow integer layer gives no estimate for a full language model. |
| [Verifiable evaluations using zkSNARKs](https://arxiv.org/abs/2402.02675) | An evaluation proof relates a particular metric and evaluation input to a particular model commitment. Generalization and other quality metrics need separate evidence. |

## Run the practice replay

```sh
PYTHONPATH=src:benchmarks python3 -m conformance.zkml.synthetic > /tmp/zkml-replay.json
PYTHONPATH=src:benchmarks python3 -m conformance.zkml.synthetic --measure > /tmp/zkml-local-replay.json
python3 tools/run_tests.py test_zkml test_conformance test_conformance_cost test_formal
python3 tools/check.py
```

The first command emits a deterministic report for 24 variants. The second adds local replay wall time and process high-water RSS. Those timings cover Python reference and receipt processing only. Synthetic practice results confer no model or cryptographic qualification.
