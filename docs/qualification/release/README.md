# Local model release rehearsal (#265)

Run from the root of Model with the existing locked dependencies.

```sh
python3 docs/qualification/release/rehearse.py --repeats 5
python3 tools/run_tests.py test_model_release
python3 tools/check.py
```

The runner reads an existing public synthetic manifest and writes a JSON report
with separate CPU and GPU cells. Each cell grades the same 14 task identities,
with two fixture families in each of seven domains and one cold and warm row per
task. The CPU cell rehearses llama.cpp. The GPU cell rehearses llama.cpp and vLLM
on the same declared host. The fixture records FP32, FP16, BF16, INT8 and INT4. These
are trial configurations, with no inference engine installation, device probing,
weight acquisition, or invocation of a converter.

The FP32 arm pins a separate conversion and tests residency at twice the
fixture's BF16 weight size. It exceeds the declared fixture memory ceiling,
even with passing quality rows. Its source is still BF16. A real FP32 control
requires evidence of an original FP32 checkpoint or an explicitly recorded
conversion, plus a compatibility decision for the exact engine and host.

## Release identity

The release envelope links the existing #11 base and packaged manifests. Their
digests and the exact behavior-changing build, weight shards, tokenizer, chat
template, generation components, runtime image and binary are pinned. The
release also retains the SBOM, provenance and licence-evidence identities.
The source precision has a separate evidence reference. A same-weight package
can change the runtime while keeping the checkpoint. A changed artifact needs
an ordered merge, conversion or quantization chain from original weight digest
to final weight digest. Every step names its tool, recipe and provenance.
Quantization metadata agrees with the exact input, recipe and quantizer
component in the packaged model's manifest.

An optional merged adapter must name the exact original base and carry a
matching, unexpired fixture qualification for that adapter build. The same
holds for the declared rollback target. The fixtures use schema-valid approvals
to test scope and expiry. Real approval would require verification of the signed
attestation, live rights, and independent qualification through #11 and #43.
The package check rebuilds the release identity from the named records before any
dry-run comparison and checks the supplied policy epoch and revocation snapshot.

## Matched comparison

| Evidence | Rule |
| --- | --- |
| Host and workload | Compare within one host cell. Pin physical host identity, admitted context, maximum output, batch, concurrency, settings, and device. An unknown or expired measurement supplies no eligibility. |
| Tokenization | Match rendered prompt digest, input token count, and ordered token sequence digest. Capture the count after the template with the same tokenizer and runtime used to generate. |
| Structured output and tools | Validate shape and canonical tool calls against the pinned registry. Compare each normalized tool result with the task reference. A structural or numeric fault is absolute. |
| Domain quality | Check every domain against its own floor and permitted loss from the baseline. Duplicate, missing, or ungraded cases cannot make a smaller release eligible. Critical failures always block selection. |
| Memory and time | Record peak separate RAM and accelerator bytes plus any shared physical pool cap. On unified memory, attribute residency once before reporting the two counters. Compare end-to-end arrival-relative time against one deadline. |
| Efficiency | Record cold and warm latency and throughput separately. Include costs from unsuccessful attempts when computing cost per verified result. Select by weight bytes after all gates, then peak residency, warm p95, and exact cost per verified result. |

Candidate choice and rollback are separate rehearsals. A failed current release
can roll back only to its named earlier release if the exact target still
passes the current matched cell and its fixture approval remains live.
Invalid or substituted current identity, revoked approval, and a blocked
predecessor lead to a stop. These actions change no deployment or runtime state.

## Owner decisions before measured use

The proposed fixture floors of 75 percent, zero per-domain loss, and two
families are for exercising the checks. The owner and independent reviewers
must set the real per-domain floors, regression margins, sample size and
uncertainty plan before any evaluation. Start with the #264 design for
custodied tasks and #172 for matched quality decisions. Keep expected answers
and test traces under evaluator custody. Establish live capability and source
rights, approved models/container images and security updates separately.

Record engine revision, binary and image digests, build flags, compiler/driver,
CPU features, accelerator and firmware, NUMA/power settings, available memory
and runtime buffer use. Compare a repeatable CPU and GPU workload using warmed
and restarted processes. Keep settings, task bytes, contexts, tool schemas,
deadline and cost accounting common within a host cell. For an engine change,
first run the same precision and checkpoint on both engines. Then vary only
the conversion/precision on each engine. Different machines or drivers need
separate cells. A chosen runtime/version still needs S18's disabled-by-default
serving review, S17's verified capacity evidence, and S05's pilot acceptance.
Use the same pinned manifest for both start and rollback. Validate storage and
runtime availability before staging, authorize the switch through the existing
governance owner workflow, then verify the served digest and capability state.

The sealed output always has `authority: NONE` and
`independent_acceptance: NOT_OBTAINED`. Wall times emitted by the rehearsal
runner measure Python validation and record construction. The latency, cost,
memory and token rate inside a cell are scripted fixture inputs.
