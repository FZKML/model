# Model candidates and routing status (#39)

**No model is approved, acquired, pinned or evaluated. No family is the default.** Each row needs a rights
decision (#9), an acquisition approval (#10) and a manifest (#11) before a comparison.

| Role | Baseline | Candidates named in #39 | Success on one task | Route today |
|---|---|---|---|---|
| Generalist | `qwen3-4b`, untried | Small local generalist | Graded correct | Abstain |
| Coding | Generalist | Qwen3-Coder-Next | Patch accepted, no regression | Abstain |
| Mathematical reasoning | Generalist | DeepSeek reasoning model, isolated or hosted | Every required calculation right | Abstain |
| Formal proof | No model | Goedel or DeepSeek prover behind a deterministic checker | The checker accepts, for the stated claim | Abstain |
| Embedding | Lexical search (#17) | Qwen3 embeddings | Every required source in the first k | Abstain |
| Reranking | Lexical search (#17) | Qwen3 reranker | Every required source in the first k | Abstain |
| Hosted escalation | Best local arm | Any approved hosted model | Same as the role it takes over | Abstain |

Compare MLX-LM and llama.cpp as separate arms before a larger vLLM service: the engine is a pinned component.

A proof model only suggests. The checker's result counts, and only for the exact claim it checked (#30). A
hosted answer is text. It never becomes test, board or proof evidence.

## Capabilities

[`portfolio.json`](portfolio.json) proposes candidates for each specialist capability. `routing.portfolio.assess()` lists what
blocks each one. It has no state for "ready".

| Capability | Candidates | Baseline | What settles a result |
|---|---|---|---|
| `engineering_reasoning` | `qwen3-4b`, `deepseek-r1-distill-qwen-32b`, `qwen3-coder-next` | `qwen3-4b` | Tests and an independent review |
| `rust_systems` | `qwen2.5-coder-7b-instruct`, `qwen3-coder-30b-a3b-instruct`, `qwen3-coder-next` | `qwen2.5-coder-7b-instruct` | Compiler, tests, emulator or board (#36) |
| `python_scientific` | `qwen2.5-coder-7b-instruct`, `qwen3-coder-30b-a3b-instruct`, `qwen3-coder-next` | `qwen2.5-coder-7b-instruct` | Recomputation outside the model |
| `federated_learning_research` | `qwen3-4b`, `deepseek-r1-distill-qwen-32b` | `qwen3-4b` | Cited passages (#16), checked by a person |
| `mathematical_reasoning` | `deepseek-r1-distill-qwen-7b`, `deepseek-r1-distill-qwen-32b` | `deepseek-r1-distill-qwen-7b` | Recomputation outside the model |
| `formal_methods` | `goedel-prover-v2-8b`, `deepseek-prover-v2-7b` | No model | Proof checker (#30) |
| `repository_comprehension` | `qwen2.5-coder-7b-instruct`, `qwen3-coder-30b-a3b-instruct`, `qwen3-coder-next` | Lexical search (#17) | Repository index (#13) |
| `literature_retrieval` | `qwen3-embedding-4b`, `qwen3-embedding-0.6b` | Lexical search (#17) | Known relevant sources, held in custody |
| `embedding_reranking` | `qwen3-embedding-4b`, `qwen3-reranker-4b`, `qwen3-embedding-0.6b`, `qwen3-reranker-0.6b` | Lexical search (#17) | Known relevant sources, held in custody |
| `test_generation_repair` | `qwen2.5-coder-7b-instruct`, `qwen3-coder-30b-a3b-instruct`, `qwen3-coder-next` | `qwen2.5-coder-7b-instruct` | Test run in the worker (#21) |
| `evidence_review` | `qwen3-4b`, `deepseek-r1-distill-qwen-32b` | `qwen3-4b` | An appointed reviewer (#6). A model only assists |

Seven baselines are small models that have not been tried either ([selection matrix](#selection-matrix)). No benchmark category measures
formal methods. No model was tested for any row: "candidate" means only that its publisher describes such a use.

## Specialists

[`specialists.json`](specialists.json) proposes, for ten kinds of engineering work, which parts to combine, with a reason for each.
Deterministic tools come first everywhere: they are the baseline, and they or a person settle the result. `later` means there is a
condition to meet first. **No model is selected, and none was tuned, fetched or run.**

| Specialist | Declared work | Role | Search | Foundation model | Classifier | Fine-tuning | What settles a result | Person decides |
|---|---|---|---|---|---|---|---|---|
| `rust_engineering` | `rust_analysis`, `rust_patch` | `coding` | compare | compare | no | later | Compiler, tests, emulator or board (#36) | No |
| `cryptographic_engineering` | `assumption_review`, `cryptographic_code_change` | `mathematical_reasoning` | compare | compare | later | no | An appointed cryptography reviewer (#6) and published test vectors | Yes |
| `zero_knowledge_research` | `proof_system_claim` | `mathematical_reasoning` | compare | compare | no | later | Proof checker (#30) for the exact claim, then a person | Yes |
| `federated_learning_research` | `federated_claim`, `aggregation_calculation` | `generalist` | compare | compare | no | later | Recomputation, and cited passages (#16) checked by a person | Yes |
| `secure_aggregation` | `aggregation_protocol_review` | `mathematical_reasoning` | compare | compare | no | no | Conformance suite (#29) and an appointed cryptography reviewer (#6) | Yes |
| `privacy_security_review` | `privacy_accounting`, `access_review` | `generalist` | compare | compare | later | no | Rules for what they cover. An appointed reviewer (#6) for the rest | Yes |
| `formal_methods` | `checker_result`, `proof_search` | `formal_proof` | compare | compare | no | later | Proof checker (#30) | No |
| `systems_engineering` | `os_evidence`, `low_level_patch` | `coding` | compare | compare | no | later | Emulator for emulated claims, board for physical claims (#36) | No |
| `documentation_retrieval` | `source_question`, `document_draft` | `embedding` | compare | later | no | no | Known relevant sources, held in custody (#37) | No |
| `regression_diagnosis` | `test_comparison`, `fault_localization` | `coding` | compare | compare | later | later | A test that fails on the defect and passes on the fix (#21) | No |

- `routing.specialists.dispatch()` takes a declared kind of work to its specialist and asks the routing matrix for a model. Today it
  always gets none, so tools and lexical search do the work. The kind is a field, never read out of a prompt.
- [`manifests/selection.json`](manifests/selection.json) lists the recorded candidates per specialist, their estimated size and what blocks each.
- [`manifests/evaluation.json`](manifests/evaluation.json) lists the arms to compare. Each adds one part to the one before, and all get the
  same public practice tasks (#38). No protected benchmark exists for any specialist, so no result can qualify one.
- `not_covered` in the same file says what the practice tasks leave out.

## Selection matrix

[`choices.json`](choices.json) proposes an order of trial for eight areas: no model, then a small one, then a larger one. The larger one
needs one listed reason, and always both `wins_matched_trial` and `fits_measured_host`. None holds today, because nothing was measured. **No model is selected.**

| Area | Without a model | Small model first | Larger | Reason to go larger | What settles a result |
|---|---|---|---|---|---|
| `general_reasoning` | Rules, recomputation and lexical search (#17) | `qwen3-4b` | `deepseek-r1-distill-qwen-32b`, `qwen3-coder-next` | `small_misses_threshold`, `cheaper_per_verified` | Cited passages, tests or a person |
| `rust_systems_engineering` | Compiler, lints and the repository index (#13) | `qwen2.5-coder-7b-instruct` | `qwen3-coder-30b-a3b-instruct`, `qwen3-coder-next` | `small_misses_threshold`, `context_too_short` | Compiler, tests, emulator or board (#36) |
| `cryptographic_research` | Published test vectors and the claim graph (#28) | `deepseek-r1-distill-qwen-7b` | `deepseek-r1-distill-qwen-32b` | `small_misses_threshold` | An appointed cryptography reviewer (#6) |
| `mathematical_reasoning` | Recomputation by tools | `deepseek-r1-distill-qwen-7b` | `deepseek-r1-distill-qwen-32b` | `small_misses_threshold`, `cheaper_per_verified` | Recomputation outside the model |
| `formal_methods_assistance` | Tactics built into the proof assistant | `goedel-prover-v2-8b` | None recorded | `small_misses_threshold`, `checker_accepts_more` | Proof checker (#30) for the exact statement |
| `semantic_embeddings` | Lexical search (#17) | `qwen3-embedding-0.6b` | `qwen3-embedding-4b` | `small_misses_threshold` | Known relevant sources, held in custody (#37) |
| `reranking` | The order of the first search | `qwen3-reranker-0.6b` | `qwen3-reranker-4b` | `small_misses_threshold` | Known relevant sources, held in custody (#37) |
| `engineering_repair` | Known fixes and a search for the failing change | `qwen2.5-coder-7b-instruct` | `qwen3-coder-30b-a3b-instruct`, `qwen3-coder-next` | `small_misses_threshold`, `cheaper_per_verified` | A test that fails on the defect and passes on the fix (#21) |

- `small_misses_threshold`: The small model was measured on a protected benchmark (#38) and misses the threshold agreed before the run.
- `wins_matched_trial`: The larger model beats the small one on the same tasks in the paired test of `routing.compare`.
- `fits_measured_host`: `plan_capacity` says it fits, for a measured host and a complete layout (#161).
- `cheaper_per_verified`: One verified result costs less, with failures and reviews counted (#146).
- `context_too_short`: Real tasks need more context than the small model was published for, even after search.
- `checker_accepts_more`: The proof checker (#30) accepts more proofs for the same number of attempts.

The reason for each row is in the same file. A small model here is a baseline to beat, not a recommendation.

### Memory

Calculated from each publisher's `config.json` ([`layouts/`](layouts/)), in GB of 10⁹ bytes. Weights as published, at 16 bits. Keys
and values also at 16 bits. **Nothing was measured.**

| Model | Weights | Cache: 2,048 tokens × 1 | 8,192 × 4 | 32,768 × 1 | 32,768 × 8 | Missing from the cache |
|---|---|---|---|---|---|---|
| `deepseek-prover-v2-7b` | 13.8 | 1.0 | 16.1 | 16.1 | 128.8 | Nothing |
| `deepseek-r1-distill-qwen-32b` | 65.5 | 0.5 | 8.6 | 8.6 | 68.7 | Nothing |
| `deepseek-r1-distill-qwen-7b` | 15.2 | 0.1 | 1.9 | 1.9 | 15.0 | Nothing |
| `goedel-prover-v2-8b` | 16.4 | 0.3 | 4.8 | 4.8 | 38.7 | Nothing |
| `qwen2.5-coder-7b-instruct` | 15.2 | 0.1 | 1.9 | 1.9 | 15.0 | Nothing |
| `qwen3-4b` | 8.0 | 0.3 | 4.8 | 4.8 | 38.7 | Nothing |
| `qwen3-coder-30b-a3b-instruct` | 61.1 | 0.2 | 3.2 | 3.2 | 25.8 | Nothing |
| `qwen3-coder-next` | 159.4 | 0.1 | 0.8 | 0.8 | 6.4 | Fixed state of 36 layers |
| `qwen3-embedding-0.6b` | 1.2 | 0.2 | 3.8 | 3.8 | 30.1 | Nothing |
| `qwen3-embedding-4b` | 8.0 | 0.3 | 4.8 | 4.8 | 38.7 | Nothing |
| `qwen3-reranker-0.6b` | 1.2 | 0.2 | 3.8 | 3.8 | 30.1 | Nothing |
| `qwen3-reranker-4b` | 8.0 | 0.3 | 4.8 | 4.8 | 38.7 | Nothing |

- These are lower limits. No runtime has stated its buffers, so `plan_capacity` (#161) answers `UNASSESSED` for every one of them.
- The cache can outweigh a small model. `deepseek-prover-v2-7b` needs more for one long proof than for its weights.
- A larger model can need less cache: `qwen3-coder-next` keeps keys and values in one layer of four only.
- Embedding and reranking models hold the cache only while they read.

Published quantized files, by their stated size ([`builds/`](builds/)):

| Model | Format | GB |
|---|---|---|
| `qwen3-4b` | Q4_K_M | 2.5 |
| `qwen3-4b` | Q8_0 | 4.3 |
| `qwen3-coder-next` | Q4_K_M | 48.4 |
| `qwen3-coder-next` | Q8_0 | 84.8 |

At four bits these are larger than parameters × 4 ÷ 8, so plan with the size of the exact file.

### Runtimes

Read from source at one commit each on 2026-12-28. None was installed or started. The future setup is a trusted Mac that holds keys and
runs small models, and perhaps a separate Linux host for large ones. The owner has decided neither.

| Runtime | Order | Hosts | Why | Commit |
|---|---|---|---|---|
| llama.cpp | First | Linux, macOS | Counts tokens before a call, has an offline switch and structured output, and runs the same files on a Mac and on Linux. | `fd36a77` |
| mlx-lm | Second, as its own arm | macOS | Separate arm on Apple hardware. Its server has no path that counts tokens and says itself that it is not recommended for production. | `bd0c171` |
| vllm | On a separate host | Linux | For a Linux inference host with accelerators and many requests at once. Runs llama and qwen2 through Transformers. 79 direct dependencies to lock. | `cfafcf1` |
| sglang | Later | Linux | Same kind of host as vLLM. Compare only once vLLM has been measured there. 84 direct dependencies to lock. | `c39c230` |
| mistral.rs | Later | Linux, macOS | The only engine here written in Rust. Token counting and offline start were not checked. | `3de766d` |

The source of every runtime names the architectures of all models above. That does not show that they run correctly. The gateway's
[backend table](../../src/gateway/README.md#backends) says how each server would be called.

### Before the first real trial

1. The owner approves acquiring one exact revision (#10), and a rights decision covers it (#9).
2. A person compares the digest of every file, and a manifest replaces the candidate (#11).
3. The runtime's dependencies are locked, and its buffers are measured on the chosen host.
4. `plan_capacity` says it fits (#161), and the pilot preflight has no open check (#162).
5. A protected benchmark and an independent evaluator exist (#37, #6).

## What the publishers say

[`candidates/`](candidates/) holds one record per exact revision, made on 2026-12-25 and 2026-12-28 from public metadata (#11). No
model file or package was fetched. These are claims, and the licence column is the publisher's label, not a rights
decision.

| Model | Parameters | GB at 16 bits | 8 bits | 4 bits | Revision | Licence label |
|---|---|---|---|---|---|---|
| `qwen3-coder-next` | 79,674,391,296 | 159.3 | 79.7 | 39.8 | `a7fbcb5c0e12` | apache-2.0 |
| `deepseek-r1-distill-qwen-32b` | 32,763,876,352 | 65.5 | 32.8 | 16.4 | `711ad2ea6aa4` | mit |
| `qwen3-embedding-0.6b` | 595,776,512 | 1.2 | 0.6 | 0.3 | `97b0c614be4d` | apache-2.0 |
| `qwen3-reranker-0.6b` | 595,776,512 | 1.2 | 0.6 | 0.3 | `e61197ed4502` | apache-2.0 |
| `qwen3-4b` | 4,022,468,096 | 8.0 | 4.0 | 2.0 | `1cfa9a720891` | apache-2.0 |
| `qwen2.5-coder-7b-instruct` | 7,615,616,512 | 15.2 | 7.6 | 3.8 | `c03e6d358207` | apache-2.0 |
| `qwen3-coder-30b-a3b-instruct` | 30,532,122,624 | 61.1 | 30.5 | 15.3 | `b2cff646eb4b` | apache-2.0 |
| `deepseek-r1-distill-qwen-7b` | 7,615,616,512 | 15.2 | 7.6 | 3.8 | `916b56a44061` | mit |
| `deepseek-prover-v2-7b` | 6,910,365,696 | 13.8 | 6.9 | 3.5 | `a8d9e14432b2` | None stated |
| `goedel-prover-v2-8b` | 8,190,735,360 | 16.4 | 8.2 | 4.1 | `dfd02e6271a5` | apache-2.0 |
| `qwen3-embedding-4b` | 4,021,774,336 | 8.0 | 4.0 | 2.0 | `5cf2132abc99` | apache-2.0 |
| `qwen3-reranker-4b` | 4,021,784,576 | 8.0 | 4.0 | 2.0 | `22e683669bc0` | apache-2.0 |

The sizes are estimates for the weights alone: parameters × bits ÷ 8. Context, activations and the engine come on
top. A quantized file is another build with its own manifest.

Settle these before asking for approval:

- **Licence text.** Qwen3-Coder-Next, the four Qwen3 embedding and reranking models, and the Goedel prover list no licence file. The
  DeepSeek prover has a file but no label.
- **Base models.** The embedding model and the reranker name `Qwen/Qwen3-0.6B-Base`, which needs its own manifest. The
  DeepSeek card names no base model, although the model's name says it was distilled onto a Qwen 32B model.
- **Code.** The Qwen3-Coder-Next revision contains two Python files, and Qwen3-Coder-30B and the Goedel prover one each. They must be left out.
- **Small files.** The hub gives SHA-256 only for large files. The others need checking once their bytes may be fetched.
- **Runtimes.** vLLM, MLX, MLX-LM, Transformers and Sentence Transformers have a recorded release, but none has a
  locked set of dependencies. The MLX and Transformers releases state no machine-readable licence.
- **Not looked up:** hosted models, quantized builds of the other models, provers larger than 8B. llama.cpp was read at one commit
  ([runtimes](#runtimes)), but no release is recorded.

Method: [`benchmarks/routing/`](../../benchmarks/routing/README.md).

## Task-bound routing

`routing.registry.registry()` links ten explicit request capabilities to the
existing specialist book and candidate catalogue. Each entry supplies the
proposed candidates, deterministic baseline, retrieval dependency, practice
coverage and specialist review boundary. The BF16 Qwen3-4B and Qwen2.5-Coder-7B
nominations remain the small generalist and coding baselines for the [local
pilot](pilot/README.md). Their matched trial still needs a reviewed runtime,
approved artifact provenance and protected evaluation.

`routing.registry.decide()` recommends an option within the original request's
allowed routes. Its constrained path checks the current matrix epoch, exact
running components, host identity and expiry, usable RAM and accelerator
memory, total input/output context, p95 latency, a hard cost ceiling, and the
lower confidence bound from evaluation. The trusted caller checks the exact
verdict and profile for every required capability at use time. Where several
qualified local arms fit, the smaller measured weight footprint wins, with
matrix order breaking ties. A synthetic profile cannot qualify an arm.

The caller may admit an applicable deterministic tool or retrieval from
permitted evidence as an explicit fallback. Multi-capability work that cannot
be resolved within the allowed route can be handed to an already authorized
specialist, or the policy abstains. Work requiring independent judgment never
selects a local model through this path. Recommendations convey no access or
execution permission. The gateway still has to recheck authorization, reserve
resources and validate the approved provider before any live use.
