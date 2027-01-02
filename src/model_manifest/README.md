# Model and dataset provenance (#11)

Answers: **is this exactly the build that was attested, complete and compatible, and does this
qualification belong to it?** It works on metadata. It never loads a model, runs repository code or
unpickles anything.

## Component graph

```mermaid
flowchart TD
  M[model.manifest] --> W[weights: every shard, and the publisher's index]
  M --> C[config]
  M --> T[tokenizer, vocabulary, merges]
  M --> S[chat template, generation config, tokenizer config]
  M --> N[module configs, such as pooling]
  M --> Q[quantization and quantizer]
  M --> A[adapters]
  M --> R[runtime]
  M --> D[model.dataset splits, by use]
  M --> B[base model manifest]
  M --> P[licence, model card, SBOM, provenance]
  A -. exact digests .-> W & C & T
  BA[model.attestation, by the builder] ==> M
  QU[model.qualification, by an independent reviewer] ==> BD((build digest))
  W & C & T & S & N & Q & A & R --> BD
```

The **build digest** covers everything that can change the output: weights in shard order with the index that maps tensors to them, config,
tokenizer, settings, quantization, adapters in order, and runtime. Documentation is left out, so a
clearer model card does not void a qualification. `differences` names the parts that changed.

## Checks

| Rejected | Code |
|---|---|
| Missing or repeated part | `missing_component`, `duplicate_component` |
| Missing, repeated or miscounted shard, or one the index lists and the manifest does not | `missing_shard`, `duplicate_shard`, `inconsistent_shards` |
| Tokenizer, vocabulary or merges other than the weights were built with | `tokenizer_mismatch` |
| Adapter made for other weights, config or tokenizer | `adapter_base_mismatch` |
| Quantizer undeclared, absent, or its source equal to its result | `quantizer_mismatch` |
| Pickle, HDF5, Keras, NumPy, Python or native library files, or a format unsuited to its role | `prohibited_format` |
| Weight file whose header is not what it claims, or hides gaps, overlaps or extra bytes | `prohibited_format`, `malformed_header` |
| A record used for training, tuning, validation or calibration, here or in a base model, that is also evaluated on | `train_evaluation_overlap` |
| Split without its index, or base model without its manifest | `split_index_missing`, `base_manifest_missing` |
| No attestation by the named, enrolled builder | `builder_not_verified`, `attestation_mismatch` |
| Qualification for a different build | `qualification_not_transferable` |
| Qualification where training data is not fully disclosed | `training_data_unknown` |
| Attestation that says no, or from a later policy epoch | `attestation_negative`, `future_policy_epoch` |
| Split whose source is unknown, in conflict or different bytes | `unknown_identity`, `source_conflict`, `split_mismatch` |
| Qualification with an evaluation set that holds no records | `evaluation_empty` |
| Qualification by someone outside governance | `reviewer_outside_governance` |
| Qualification by someone who shares the builder's controller | `reviewer_not_independent` |

`Verifier.rights` additionally requires a live decision from #9 for each part: `storage` for files,
`training` or `fine_tuning` for data used that way, base models included.

## Candidates

`model_candidate` and `package_candidate` read one public metadata page and seal what the publisher says: exact
revision, files, sizes, hashes, licence label and declared dependencies. **No file is fetched, and a candidate is
never approved by this record.** It gives rights (#9) and acquisition (#10) something exact to decide about.

- `gaps(candidate)` lists what is still missing for a valid manifest.
- `check_bytes(candidate, path, data)` shows that bytes fetched later are the listed file, and gives their SHA-256.
- `same_files(candidate, manifest)` refuses a manifest with a file left out, added or changed. A quantized or
  converted build is another model, with the source as its base.

Python files, images and pickles get no role, so they stay out of a build. The hub gives SHA-256 only for large
files. For the others there is a Git id, which uses SHA-1, so `digest_unknown` stays until the bytes are checked.

## Manifest 1.1.0

It adds two roles. `tokenizer_config` sets special tokens, and sometimes the chat template. `module_config` sets
layers such as pooling, which change every embedding. Version 1.0.0 had no place for either, so two builds that
answer differently could share a digest. A build without such files keeps the digest it had.

**Use 1.1.0 for new manifests.** A 1.0.0 manifest cannot show that such a file was left out; `same_files` can.

## Split index

One line per distinct record: the lowercase SHA-256 of the record's canonical bytes, then a newline.
Lines are sorted, with no repeats. `records` is the number of lines.

Hashes of short or guessable records can be reversed by trial. Treat an index as confidential when its
dataset is.

## Order of use

File names are not part of a build, except that an index refers to shards by name.

Call `check_header` on weight files once #10 has verified their bytes, since a header can only be
trusted if the whole file matched its digest. Then call `Verifier.manifest`, and `Verifier.qualified`
each time a result is relied on.

## Limits

- Overlap means identical records. Paraphrases, translations and near-duplicates are not found.
- For GGUF, only the fixed 24-byte header is checked. For safetensors, the whole header is.
- `complete` disclosure is the builder's word.
- The format list does not prove that a runtime parses those formats safely. That is #19 and #21.
- The SBOM and provenance files are identified, not interpreted.
- A base model is pinned by digest, but its own attestation is not checked again here.
- Results also depend on hardware, which the build digest does not cover (#31).

### Offline pilot preflight (#162)

Call `model_manifest.pilot.preflight` with a sealed candidate record, a route
(`generalist` or `coding`), an explicit UTC time and policy epoch, and optional
`Material`. The no-material form reports the gaps in a nomination. Material
includes the original manifest and signed attestation, governance qualification,
live rights decisions, runtime lock, host and layout records, expected gateway
identity, and a deadline. Use the existing manifest verifier to supply the
registered sources, evaluated datasets and pinned dependency-lock bytes. The
first pilot preflight compares unconverted files. A converted build requires
its own provenance and qualification.

The sealed report distinguishes unresolved evidence from rejected evidence.
It pins the verified records and digests for the count/generation identity and
engine lock. Only a complete synthetic case can produce `REHEARSAL_ONLY`.
`rehearse` checks a recorded count and response against that pinned identity
and reports only fixed reasons and numeric usage. The real entry point
`run_local` refuses all calls. The owner has to authorize a separate local
gateway change under #19 after intake approval and the host review under #22.
No permission survives a change in rights, runtime, artifact, host or expiry.

Run the offline readiness regressions with
`python3 tools/run_tests.py test_model_pilot test_model_manifest test_model_candidate`.

### Local build profile

`describe_build` binds an original publisher nomination to the manifest,
builder attestation, model configuration, and an exact runtime revision.
It records the weight, tokenizer and template digests, the publisher's
parameter count, and the declared memory requirements. The dependency
lock is a digest-pinned JSON array with one unique row per dependency,
sorted by name. Each row has `name`, `revision`, `digest` and `license`.
Use the profile alongside the existing manifest and rights decisions.
Declared hardware requirements describe the build. Host measurements,
license and dependency approval, and authorization still require their
respective owners. Converted models need separate manifests for their
new weights and base provenance.

The profile verifies the template bytes. A standalone template must decode
as nonempty UTF-8. An embedded template must be a nonempty string in the
digest-checked tokenizer settings. If both are present their text must agree
exactly. A settings file with no template cannot stand in for one.

Original-build profiles also check the exact config for quantization or
compression metadata. An explicitly converted build needs its own verified
conversion lineage and profile, even if the published container is safetensors.

### Recorded local runtime lifecycle (#162)

`runtime_replay.run_recording` takes the existing sealed pilot preflight
and engine lock, plus typed fixture replies for startup, warmup, count,
stream chunks, termination, and teardown. It checks the same model,
tokenizer, template, runtime and request during counting and generation.
It records synthetic stage durations, token usage, cost and teardown
evidence. The request input is an opaque digest. Reply text stays out of
the result. There is no endpoint, executable path, provider callback or
live transport in this interface.

The capability table distinguishes llama.cpp GGUF and vLLM/PyTorch
safetensors plans from an ONNX route, which still needs a supported
manifest format, and a Rust GGUF candidate, which still needs an exact
implementation lock. Platform entries describe candidate requirements.
Pinning an engine and rehearsing its lifecycle grants no runtime approval.

Preflight accepts an exact build profile pin and live intake evidence for
the storage identities. It pins the resulting build profile and custody
records and limits the preflight expiry to the earliest applicable decision.
Supplying partial custody leaves the acquisition check unresolved, even for
a synthetic fixture. Non-synthetic preflight requires a build profile and
still requires the independent host and activation decisions.

The rehearsal lock binds explicit maximum cost, wall time and output tokens.
Material-backed preflight uses schema 1.1.0 and records missing ceilings as
`UNASSESSED`. Nomination-only reports keep schema 1.0.0. The scripted runner
accepts narrower workload requests and refuses higher limits before startup.
Older records remain readable. The lock and ceilings convey no runtime
authorization.
