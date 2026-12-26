# Model gateway (#19)

Answers: **what did exactly this model say to exactly this request?** or **why was there no call?**
There is one provider per gateway, one attempt per request, and no second choice. A failure is an answer.

**No model runs here.** The gateway accepts only a provider whose boundary is `mock`. The adapters for
real backends build and read bytes, and the only transport raises `network_disabled`. Nothing here can
download a model. No backend was started or measured, and mock answers show nothing about quality.

## Order of checks

1. The profile is a current record signed by a governance policy owner, and the request names it exactly.
2. Tools and response shape are allowed. The text matches the request's digest, class and sources.
3. A local build passes `Verifier.qualified` (#11). Its build, tokenizer and template match the profile.
4. The provider reports the same identity as the profile: route, destination, backend, version, model,
   build, tokenizer, template and context size.
5. The broker's decision (#20) for this request is redeemed, once.
6. The rights engine (#9) allows every source now: `rag` for a local route, `external_inference` for hosted.
   A hosted request also spends its export capability.
7. The provider counts the prompt tokens. **This is the first time it sees the prompt**, so the receipt says
   `provider_called` from here on. Prompt plus largest answer must fit the context, the tokens and the
   highest cost allowed. Nothing is truncated. A request that does not fit has still used its decision.
8. The provider answers once. Lease, model revocation and the time limit are checked at each step.
9. The reply is checked before anything is returned, and a receipt is written.

A failed reply check returns no text, only a reason.

## Reply checks

| Code | Cause |
|---|---|
| `identity_mismatch` | Another model, build, route or destination answered, or the model changed during the call |
| `token_count_mismatch` | The provider used another number of prompt tokens than it counted, so the prompt was changed or cut |
| `reply_truncated`, `reply_too_large`, `budget_exceeded` | The answer is cut, or over a limit |
| `unexpected_tool`, `duplicate_tool_call`, `invalid_tool_arguments` | A tool that was not offered, or arguments outside its shape |
| `invalid_structured_output` | Not exactly one JSON object of the requested shape. Nothing is repaired |
| `malformed_reply`, `provider_failed` | Unreadable, or a crash. The provider's own message is dropped, because it can contain the prompt |
| `redirect_refused`, `unexpected_destination` | A redirect, or another address answered. The gateway does not follow or ask again |
| `lease_ended`, `revoked`, `stopped`, `time_exceeded` and similar | Cancelled |

A tool call in a result is a proposal. Running it needs its own broker action. Generated text is labelled
untrusted, with the class of the prompt, and cannot become a `system` message.

## Hosted route

Off unless the gateway is built with `offline=False`. A hosted call also needs all of these:

- a signed profile that names the exact destination, and claims no build, because a service cannot prove one;
- public data only, and a redaction report bound in the request;
- `external_inference` rights for every source;
- an `external_inference` capability for exactly this request, with an independent review (#5, at most 300 seconds).

A failed local call never leads to a hosted one: that is a new request, under another profile, with its own
approvals.

## Backends

Read from upstream documentation and source on 2026-12-24, at mlx-lm `bd0c171`, llama.cpp `aa23e88` and
vLLM `cd32c41`. Not tested against a running server.

| Backend | Counts tokens | Structured output | Decision |
|---|---|---|---|
| MLX-LM server | No endpoint found | No request field found | Needs a local `TokenCounter`, whose tokenizer and template digests must match the build. Its documentation says it is not recommended for production |
| llama.cpp server | `/v1/chat/completions/input_tokens` | `response_format` | First candidate for a local trial |
| vLLM | `/tokenize` | `response_format` | Candidate for a separate Linux inference host |
| Other compatible endpoint | Not assumed | Not assumed | Needs a local `TokenCounter`, and its behaviour written down |
| Hosted | Not assumed | `response_format` | Not usable yet: no provider or destination is approved |

Every server must be started by a launcher that has verified the files. A server's own statement about its
model is a name, not proof, so `HttpProvider` takes its identity from the launcher. Requirements for it:

- **All**: local files only, listen on loopback only, one model, no network for the process.
- **MLX-LM**: requests can name another model, adapter or draft model, and a missing model is downloaded.
  The adapter sends only the pinned name.
- **llama.cpp**: use `--offline`. Leave `--props` off, and use no router mode, because it loads models by
  itself. Prompt hints are on by default and change the prompt, so the adapter turns them off.
- **vLLM**: `--api-key` protects only some paths, so put a proxy in front that allows two paths,
  `/v1/chat/completions` and `/tokenize`. Never set `VLLM_SERVER_DEV_MODE`. Use `--generation-config vllm`,
  or sampling defaults come from the model's files.

## Testing without a server

`OfflineProvider` sends the exact request bytes of a backend to a `ScriptedTransport`, which returns written
replies and can reach nothing. `tests/test_gateway_offline.py` runs all four local formats through the whole
gateway: wrong model, context and token limits, cost, tool calls, structured output, revocation, cancellation,
timeout, redirects, other addresses, HTTP errors and broken bodies.

The replies are written from the upstream documentation, not recorded from a server. They show how the gateway
reacts, not how a server behaves.

Before any of these is enabled: authorization, a transport with a fixed address and no redirects, a launcher
with the checks above, a recorded comparison of counted and used tokens, and a change to `Gateway`.

## Limits

- Digests of a short prompt or answer can be guessed. Treat receipts as sensitive as the prompt.
- The gateway trusts the labels it gets. Whoever reads a source must label it correctly.
- If the process dies during a call, the decision stays spent and there is no receipt.
- A hanging token count cannot be cancelled: `count` has no step. The transport must have its own time limit.
- Whole-second clock. Cancellation is as quick as the provider's steps.
- Tool arguments are flat: text, whole numbers from 0, and yes or no.
