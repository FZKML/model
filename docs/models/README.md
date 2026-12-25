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

Method: [`benchmarks/routing/`](../../benchmarks/routing/README.md).
