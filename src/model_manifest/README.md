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
  M --> S[chat template, generation config]
  M --> Q[quantization and quantizer]
  M --> A[adapters]
  M --> R[runtime]
  M --> D[model.dataset splits, by use]
  M --> B[base model manifest]
  M --> P[licence, model card, SBOM, provenance]
  A -. exact digests .-> W & C & T
  BA[model.attestation, by the builder] ==> M
  QU[model.qualification, by an independent reviewer] ==> BD((build digest))
  W & C & T & S & Q & A & R --> BD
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
