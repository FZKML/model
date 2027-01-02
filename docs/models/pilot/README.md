# First local specialist pilot

The [sealed dossier](bundle.json) is a blocked preparation record for two
original, BF16 safetensors nominations. Its timestamp is the catalogue
snapshot time so that another checkout can reproduce the bytes.

| Route | Publisher and revision | Parameters | Catalogue context |
| --- | --- | ---: | ---: |
| Generalist | Qwen/Qwen3-4B at `1cfa9a7208912126459214e8b04321603b3df60c` | 4,022,468,096 | 40,960 |
| Coding | Qwen/Qwen2.5-Coder-7B-Instruct at `c03e6d358207e414f1eca0bb1891e29f1db0e242` | 7,615,616,512 | 32,768 |

The publishers report Apache-2.0. The dossier pins their source metadata,
weight SHA-256 digests, tokenizer revisions and listed tokenizer settings.
The effective chat template needs to be extracted from the acquired settings
under the approved intake path, digested, and checked by both token counting
and generation. No approved model build or independent licence review exists.

For the matched trial, the dossier nominates the catalogue vLLM source revision
`cfafcf14164b6e54868c8fe9164c90e72509705d` on a dedicated Linux accelerator
host. This preserves the candidates' original safetensors and uses the same
engine for both routes. The owner must pin and review the engine image, driver,
kernel, accelerator backend, exact transitive dependencies and offline
settings. There is no selected or measured host. The catalogue's published
Qwen3-4B GGUF is a separate derivative with separate provenance, runtime and
evaluation requirements. A comparable coding GGUF baseline is absent.

## Reproduce the offline preparation

```bash
python3 docs/models/pilot/build.py > /tmp/fzkml-pilot-bundle.json
cmp docs/models/pilot/bundle.json /tmp/fzkml-pilot-bundle.json
python3 tools/check.py --file /tmp/fzkml-pilot-bundle.json
python3 docs/models/pilot/rehearse.py --route both > /tmp/fzkml-pilot-rehearsal.json
python3 tools/run_tests.py test_build_profile test_intake_custody test_model_pilot test_runtime_replay test_pilot_dossier test_trial_service test_isolation_qualification
```

The second command-line tool can also rehearse `generalist` or `coding`.
It pins the dossier digest and emits a cold start, a run with warmup, and a
cancelled run with teardown for each selected route. It replays invented
identities and reports recorded durations, tokens and cost. The live fields
remain null. The command accepts no model path, runtime endpoint, prompt or
download destination.

The tests exercise the offline preflight with two invented manifests and
recorded counts and replies. The shared #218 replay checks the load arithmetic
and attempt accounting. The dossier pins the #223 attempt contract and the
#22 host judge. A blank host measurement remains undecided. Synthetic cost
per independently verified result remains unavailable.

## Compare one checkpoint across domains

```bash
python3 docs/models/pilot/compare.py > /tmp/fzkml-pilot-comparison.json
```

This offline rehearsal binds the same retrieval-only reference, generalist and
coding routes to each task set, prompt protocol, budget and sampling seed. Use
one candidate checkpoint across Rust, Python, scientific reasoning, mathematics
and cryptographic conformance. Rust needs compile and regression evidence.
Python needs executable references for numerical results. Scientific reasoning
needs reproducible assumptions and citations. Mathematics needs exact
recomputation. Cryptographic conformance needs published known-answer tests
and independent review of the implementation contract.
The script uses invented replies and keeps all quality findings `UNASSESSED`.

| Published build | Stated BF16 weight bytes | Estimated KV bytes for one 8,192-token sequence |
| --- | ---: | ---: |
| Qwen3-4B | 8,044,982,000 | 1,207,959,552 |
| Qwen2.5-Coder-7B-Instruct | 15,231,271,864 | 469,762,048 |

Both rows come from the dossier's exact catalogue layouts. The smaller
checkpoint has a larger cache at the matched context. The table excludes
runtime and temporary buffers, reservation, activations and other concurrent
sequences. Fit and throughput require a measured host.

Before a real trial, freeze independent per-domain thresholds and the
same evaluator-only split, prompt protocol, runtime, context and spend caps.
Apply the same evidence, critical failure and cost rules to every arm. Consider
a single checkpoint first if it meets every required domain threshold and
fits the approved resource envelope. A routed combination or quantized build
needs a separate matched comparison when the single-checkpoint results justify it.

### Baseline fit and alternatives

Assess Qwen3-4B first for general scientific reasoning and mathematics. Its
catalogue weights are smaller, while its cache at matched context is larger
than the coding baseline's. Use Qwen2.5-Coder-7B-Instruct as the nominated
Rust and Python comparator. Its coding specialization gives a reason to test
it, and its scientific and mathematical accuracy remain unmeasured. Apply
the exact same cryptographic known-answer and API-contract gates to both.
A candidate has to meet every domain's independently scored threshold.

DeepSeek-R1-Distill-Qwen-7B at `916b56a44061fd5cd7d6a8fb632557ed4f724f60`
is a later mathematics comparator if neither nomination meets the reasoning
threshold. Its catalogue records 7.6B parameters and an MIT licence label.
Assess lineage and rights independently before including it. Qwen3-Coder-30B-A3B
at `b2cff646eb4bb1d68355c01b18ae02e7cf42d120` has about 61 GB of original
BF16 weights alone. Its memory requirements justify deferring it from the
proposed 24 GiB single-accelerator trial. Any quantization or offload option
requires a separately pinned and measured build.

## Decisions for an authorized local trial

Generate the request from the sealed dossier and exact public catalogue
records. It lists every file in the requested acquisition scope, including the
weight, config, tokenizer and licence files. Publisher SHA-256 digests and Git
blob IDs are listed separately. Establish full SHA-256 closure and the effective
chat-template digest in quarantine before evaluating a build.

```bash
python3 docs/models/pilot/approval.py > /tmp/fzkml-pilot-approval-request.json
```

The proposed initial cell is one dedicated Linux accelerator host, one active
sequence, 8,192 context tokens, 512 batch tokens and 256 output tokens per
attempt. The requested host floors are 32 GiB of RAM and 24 GiB of accelerator
memory. Fit still depends on a measured layout and runtime buffers. The exact
model-file inventory totals 23,303,730,934 bytes across both nominees. Reserve
at least 46,607,461,868 bytes for separate quarantine and verified copies,
within a proposed 64 GiB model-artifact cap. Budget the approved runtime image,
dependencies and receipts separately.

Request at most one hour of pilot runtime within a 72-hour approval lifetime
and a total USD 25 pilot cap, including failed attempts. The owner must record
the actual authorized principal, approved storage location, measured host ID,
clock start and expiry, retention and rollback owner, and approved ceilings.
Reviewers should approve or deny each exact acquisition inventory separately
from any evaluation-only execution order. Reduce the workload or defer if
there is no independently assessed fit inside the proposed bounds.

Both nomination records report `training_data_unknown`. The current model
qualification gate requires complete training-data disclosure for the build
and every base manifest. The model builder and independent evaluator must
supply that lineage evidence or keep the candidate unqualified. A host or
spend approval cannot settle this requirement.

1. The intake and rights reviewers approve exact files, derivatives and
   licences in [#10][intake] and [#11][provenance]. Register and verify bytes
   inside quarantine, pin every base, tokenizer, template and settings file,
   and record the attestation and live per-artifact rights. Admit exclusively
   authorized local inputs under their declared purpose, with evaluator
   material kept under evaluator custody. Limit logs to opaque metadata and
   digests. Deny hosted fallback, network egress and raw prompt retention.
2. The runtime and host owners pin the engine and dependency lock, verify
   the same identity across token counting and generation, and obtain an
   independently reviewed host measurement using [#22][host]. Measure
   available CPU and accelerator memory, runtime buffers, reserves and
   throughput. Assess the exact layout with #161 before any route is enabled.
3. The independent evaluator freezes the matched task set, seed, thresholds
   and caps under [#172][evaluation]. Use the same prompts, verified
   retrieval inputs, budgets and scoring for retrieval-only, generalist and
   coding arms. Exclude tuning and practice tasks from the evaluator-only
   holdout, check overlap and provenance, and preregister stopping criteria.
4. The owner decides the spend and wall-time ceilings, the pilot expiration
   and the authorized principal. The governance reviewer records the exact
   qualification under [#43][qualification]. The gateway owner separately
   authorizes any limited local route change under [#19][gateway].

After those decisions, use the authorized gateway operator entry point for
the pinned build only. Start from an empty local cache, then warm up and
repeat using the same inputs. Sweep the planned context, concurrency and
batch cells only where admission permits. Run cancellation, deadline,
revocation and teardown checks and reconcile each attempt and charge with
its receipt before retrying. Capture cold and warm latency, prompt and output
tokens per second, peak host and accelerator memory, citation validity,
unsupported answers, abstention and cost per independently verified result.
A missing cost or unknown host prevents interpreting the run as ready.

### Operator inputs and commands after approval

| Input | Exact value the owner supplies |
| --- | --- |
| Runtime | Reviewed local executable or image digest, locked dependencies and driver, and destination bound to the approved local gateway |
| Model | Verified local weight and tokenizer directories, the extracted template file, and the same build, tokenizer and template digests for count and generation |
| Admission | Limits for context, sequences, batch tokens, attempt wall time, cost and expiry from the measured layout and the approved trial |
| Evaluation | Sealed matched trial plan, seed, opaque evaluator-only split handles and scoring rules |
| Governance | Assessed host, current approval and rights records and named rollback owner |

Use the approved engine image in the offline host boundary. The runtime
owner verifies its CLI before recording the launch invocation for the exact
image. The nominated vLLM invocation takes these values from each authorized
route's manifest and admission decision.

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 VLLM_NO_USAGE_STATS=1 \
  vllm serve "$FZKML_MODEL_DIR" \
    --tokenizer "$FZKML_TOKENIZER_DIR" --chat-template "$FZKML_TEMPLATE_FILE" \
    --served-model-name "$FZKML_SERVE_ID" --dtype bfloat16 \
    --host 127.0.0.1 --port "$FZKML_LOCAL_PORT" \
    --max-model-len "$FZKML_CONTEXT_TOKENS" --max-num-seqs "$FZKML_SEQUENCES" \
    --max-num-batched-tokens "$FZKML_BATCH_TOKENS" --no-enable-log-requests
```

Use the invocation as the command of an approved, supervised pilot unit. For
a Linux pilot approved to use a user systemd supervisor, bind the unit name
to that run in the operator record. After the gateway stops admission and
reconciles all attempts, stop that exact unit and verify it is inactive.

```bash
systemctl --user stop "$FZKML_PILOT_UNIT"
test "$(systemctl --user show --property=ActiveState --value "$FZKML_PILOT_UNIT")" = inactive
```

The local address is reserved for the authorized gateway. Restrict its
access and block outbound traffic at the host boundary. The gateway owner
still has to provide the enabled operator entry point under #19. The
repository's current local execution entry point refuses all real requests.
The invocation above has no live runtime test or image approval.

Run the retrieval-only reference once for each matched configuration. For
each local route, record a cold start after teardown and a warm run after
the recorded warmup. Keep seed, authorized inputs and scoring fixed. Record
time to first token, separate prompt and output rates, and peak process and
accelerator resident memory during both runs. Publish the exact request
count and attempted budget alongside p50 and p95. Score correctness and
citations against the frozen evaluation criteria. Divide measured total
cost by the number of independently verified results and leave the ratio
unassessed if cost is missing or there are no independently verified
results. Keep evaluator material in its existing custody.

On a failed gate, revoked decision, expired permit, unexpected destination
or identity change, stop admission and cancel outstanding attempts. Reconcile
usage, restore the frozen retrieval-only route, remove the local profile and
quarantine or retire the artifacts under the owner's retention rules. Record
the independent acceptance and evidence validity separately from the
implementation and replay results.

[intake]: https://github.com/FZKML/model/issues/10
[provenance]: https://github.com/FZKML/model/issues/11
[host]: https://github.com/FZKML/model/issues/22
[evaluation]: https://github.com/FZKML/model/issues/172
[qualification]: https://github.com/FZKML/model/issues/43
[gateway]: https://github.com/FZKML/model/issues/19
