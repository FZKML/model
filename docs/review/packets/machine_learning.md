# Review packet: machine_learning

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Do the model manifest and the gateway pin everything that changes a model's behaviour, and are the learning claims in Core's experiments stated no more strongly than their runs allow?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml | `43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37` |

A review covers these commits only.

## Scope in this repository

- `src/gateway/`
- `src/model_manifest/`
- `src/semantic_retrieval/`
- `src/specialization_plan/`

## Expertise needed

Training and serving of language models: tokenizers, quantization, templates, sampling. Reading learning experiments critically.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `src/model_manifest/digests.py` | what identifies a build |
| model | `src/model_manifest/containers.py` | GGUF and safetensors headers |
| model | `src/gateway/gateway.py` | what a call is allowed to do |
| model | `docs/models/README.md` | candidates, none approved |
| fzkml | `specs/models/model-registry-v1.json` | Core's models |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_model_manifest
python3 tools/run_tests.py test_gateway
```

## Accept only if

1. Two builds that can answer differently have different digests, or the exception is written down.
2. Prompt template, tokenizer, quantization and adapters are all part of the identity.
3. The gateway cannot be talked into a tool, model or data class it was not given.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- No model was downloaded, trained, run or evaluated.
- Only the fixed 24-byte GGUF header is checked.
- Near-duplicate training and evaluation records are not found.
