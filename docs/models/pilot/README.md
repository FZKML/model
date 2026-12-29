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
python3 tools/run_tests.py test_model_pilot test_pilot_dossier test_trial_service test_isolation_qualification
```

The tests exercise the offline preflight with two invented manifests and
recorded counts and replies. The shared #218 replay checks the load arithmetic
and attempt accounting. The dossier pins the #223 attempt contract and the
#22 host judge. A blank host measurement remains undecided. Synthetic cost
per independently verified result remains unavailable.

## Decisions for an authorized local trial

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
