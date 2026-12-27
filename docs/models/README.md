# Model candidates and routing status (#39)

**No model is approved, acquired, pinned or evaluated. No family is the default.** Each row needs a rights
decision (#9), an acquisition approval (#10) and a manifest (#11) before a comparison.

| Role | Baseline | Candidates named in #39 | Success on one task | Route today |
|---|---|---|---|---|
| Generalist | To be chosen | Small local generalist | Graded correct | Abstain |
| Coding | Generalist | Qwen3-Coder-Next | Patch accepted, no regression | Abstain |
| Mathematical reasoning | Generalist | DeepSeek reasoning model, isolated or hosted | Every required calculation right | Abstain |
| Formal proof | No model | Proof assistant model behind a deterministic checker | The checker accepts, for the stated claim | Abstain |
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
| `engineering_reasoning` | DeepSeek distill, Qwen3-Coder-Next | Missing | Tests and an independent review |
| `rust_systems` | Qwen3-Coder-Next | Missing | Compiler, tests, emulator or board (#36) |
| `python_scientific` | Qwen3-Coder-Next | Missing | Recomputation outside the model |
| `federated_learning_research` | DeepSeek distill | Missing | Cited passages (#16), checked by a person |
| `mathematical_reasoning` | DeepSeek distill | Missing | Recomputation outside the model |
| `formal_methods` | **None identified** | No model | Proof checker (#30) |
| `repository_comprehension` | Qwen3-Coder-Next | Lexical search (#17) | Repository index (#13) |
| `literature_retrieval` | Qwen3 embedding | Lexical search (#17) | Known relevant sources, held in custody |
| `embedding_reranking` | Qwen3 embedding and reranker | Lexical search (#17) | Known relevant sources, held in custody |
| `test_generation_repair` | Qwen3-Coder-Next | Missing | Test run in the worker (#21) |
| `evidence_review` | DeepSeek distill | Missing | An appointed reviewer (#6). A model only assists |

Seven capabilities have no baseline, because no small general model has been chosen. No benchmark category measures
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
  Formal methods still has no candidate.
- [`manifests/evaluation.json`](manifests/evaluation.json) lists the arms to compare. Each adds one part to the one before, and all get the
  same public practice tasks (#38). No protected benchmark exists for any specialist, so no result can qualify one.
- `not_covered` in the same file says what the practice tasks leave out.

## What the publishers say

[`candidates/`](candidates/) holds one record per exact revision, made on 2026-12-25 from public metadata (#11). No
model file or package was fetched. These are claims, and the licence column is the publisher's label, not a rights
decision.

| Model | Parameters | GB at 16 bits | 8 bits | 4 bits | Revision | Licence label |
|---|---|---|---|---|---|---|
| `qwen3-coder-next` | 79,674,391,296 | 159.3 | 79.7 | 39.8 | `a7fbcb5c0e12` | apache-2.0 |
| `deepseek-r1-distill-qwen-32b` | 32,763,876,352 | 65.5 | 32.8 | 16.4 | `711ad2ea6aa4` | mit |
| `qwen3-embedding-0.6b` | 595,776,512 | 1.2 | 0.6 | 0.3 | `97b0c614be4d` | apache-2.0 |
| `qwen3-reranker-0.6b` | 595,776,512 | 1.2 | 0.6 | 0.3 | `e61197ed4502` | apache-2.0 |

The sizes are estimates for the weights alone: parameters × bits ÷ 8. Context, activations and the engine come on
top. A quantized file is another build with its own manifest, and none has been identified yet.

Settle these before asking for approval:

- **Licence text.** None of the three Qwen revisions lists a licence file.
- **Base models.** The embedding model and the reranker name `Qwen/Qwen3-0.6B-Base`, which needs its own manifest. The
  DeepSeek card names no base model, although the model's name says it was distilled onto a Qwen 32B model.
- **Code.** The Qwen3-Coder-Next revision contains two Python files. They must be left out.
- **Small files.** The hub gives SHA-256 only for large files. The others need checking once their bytes may be fetched.
- **Runtimes.** vLLM, MLX, MLX-LM, Transformers and Sentence Transformers have a recorded release, but none has a
  locked set of dependencies. The MLX and Transformers releases state no machine-readable licence.
- **Not looked up:** llama.cpp and its GGUF builds, proof assistant models, a small general model, hosted models.

Method: [`benchmarks/routing/`](../../benchmarks/routing/README.md).
