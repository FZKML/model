# Model gateway (#19)

Answers: **what did exactly this model say to exactly this request?** or **why was there no call?**
There is one provider per gateway, one attempt per request, and no second choice. A failure is an answer.

**No model runs here.** The gateway accepts only a provider whose boundary is `mock`. The adapters for
real backends build and read bytes, and the only transport raises `network_disabled`. Nothing here can
download a model. No backend was started or measured, and mock answers show nothing about quality.

## Synthetic single-model session (#268)

`LocalServing` requires explicit `enable_synthetic=True`, a sealed
`inference.local_session` produced as `NO_DECISION`, and exact in-memory recorded
responses. The session pins one model, tokenizer, template, artifact, runtime,
host, signed profile, request and broker decision. Synthetic startup reports
required and available bytes. Unknown capacity or a requirement beyond the
bound stops the session before counting.

The gateway checks the session and still spends its normal broker decision.
Expiry and revocation are checked before startup and at the supervised call
boundaries. The session accepts only public synthetic requests for a loopback
profile. Its typed engineering, exact arithmetic, verification-record,
federation and Rust/OS calls are inert proposals. An approved signed profile
selects the shapes it offers.

Run `python3 tools/run_tests.py test_gateway_local_serving` for the offline
rehearsal. A future real adapter requires a separately approved runtime lock,
measured host, exact artifact custody and a signed activation decision. For
rollback, stop new sessions, revoke affected bindings, reconcile outstanding
attempts and return to retrieval-only operation.

## Operator rehearsal and activation handoff

The operator command exercises one synthetic local model with a signed
synthetic profile and broker decision. It uses the same gateway and attempt
journal as an ordinary call. It emits a redacted report with the binding,
identity, receipt, usage and attempt digests. It takes no checkpoint, prompt,
host or runtime path. An omitted synthetic opt-in refuses the command.

```bash
PYTHONPATH=src python3 -m gateway local-rehearsal --enable-synthetic --backend vllm
PYTHONPATH=src python3 -m gateway local-rehearsal --enable-synthetic --backend llama_cpp
```

The vLLM arm rehearses the separate tokenization and completion endpoints for
the runtime nominated in #236. The llama.cpp arm rehearses its chat-token
count and completion endpoints. A GGUF conversion would need a separate
manifest and evaluation under #11 and #236. Recorded counts establish packet
compatibility only. The runtime owner still needs exact count-versus-usage
evidence from the chosen image and chat template before activation.

A later activation decision needs all of the following references on the
same scoped order.

| Owner | Evidence and authorized limit |
| --- | --- |
| Artifact and model owners (#10, #11, #162, #236) | One verified checkpoint, complete lineage, weight and tokenizer digests, effective template digest, and current rights and custody. |
| Runtime and host owners (#19, #22, #161) | One reviewed runtime image and dependency lock, independently measured isolated host, a fixed loopback destination, reviewed count and completion routes, and measured memory and admission ceilings. |
| Evaluation and governance reviewers (#6, #43, #172) | Independent qualification, exact request purpose and data class, expiry and cancellation authority, and explicit limits on time, output bytes, tokens, cost and permitted tool proposal types. |
| Operator | Approved local supervisor identity, revocation handle, stop and teardown evidence, and a named rollback owner. |

The approved launcher must verify artifact and runtime pins before bringing
up the isolated endpoint. It must constrain routes to tokenization and
completion, refuse redirects, keep outbound networking disabled, and use
the same binding for both calls. A scoped activation order is separate from
the synthetic session record. Tool proposals still require the broker.
Neither a passing rehearsal nor a published checklist grants a live order.

To roll back, stop admissions, revoke the exact session, cancel the request
under its approved supervisor and obtain evidence that its executor stopped.
Reconcile the affected attempt before considering any retry. Keep an
unconfirmed outcome and its accounting reservation in the journal. Return
to retrieval-only operation and record the rollback under #236.

## Order of checks

1. The profile is a current record signed by a governance policy owner, and the request names it exactly.
2. Tools and response shape are allowed. The text matches the request's digest, class and sources.
3. A local build passes `Verifier.qualified` (#11). Its build, tokenizer and template match the profile.
4. The provider reports the same identity as the profile: route, destination, backend, version, model,
   build, tokenizer, template and context size.
5. The attempt is stored, then its highest cost is held in the budget (#40), if there is one. Only then is the
   broker's decision (#20) for this request redeemed, once.
6. The rights engine (#9) allows every source now: `rag` for a local route, `external_inference` for hosted.
   A hosted request also spends its export capability.
7. The provider counts the prompt tokens. **This is the first time it sees the prompt**, so the receipt says
   `provider_called` from here on. Prompt plus largest answer must fit the context, the tokens and the
   highest cost allowed. Nothing is truncated. A request that does not fit has still used its decision.
8. The provider answers once. Lease, model revocation and the time limit are checked at each step, and every
   0.2 seconds while it reports no step. That holds for counting too.
   The stop grace also applies to a provider that keeps reporting progress after refusal.
9. The reply is checked. The receipt and the end of the attempt are stored together, and only then is anything
   returned.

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

## One attempt, whatever happens (#166, #168)

An attempt is one use of one decision. [`inference.attempt`](../../schemas/inference/attempt-1.0.0.json) binds it
to the request, profile, build, lease, decision, reserved amounts and deadline. Each state is stored
**before** the step it allows:

```mermaid
stateDiagram-v2
  [*] --> CREATED: request, profile and decision fit
  CREATED --> RESERVED: cost held in the budget
  RESERVED --> AUTHORIZED: decision redeemed
  AUTHORIZED --> COUNTING: provider may see the prompt
  COUNTING --> GENERATING: provider may generate
  GENERATING --> SETTLED: usage known
  GENERATING --> INDETERMINATE: outcome or usage unknown
  CREATED --> CANCELLED
  RESERVED --> CANCELLED
  AUTHORIZED --> CANCELLED
  COUNTING --> CANCELLED: never generated
  GENERATING --> CANCELLED: stopped for a known reason
  CANCELLED --> SETTLED: reconciled
  INDETERMINATE --> SETTLED: reconciled
```

`usage` is null from the moment a provider may have worked until it is known. It is known only if the right model
reported it for the prompt that was counted. Then the broker gets no usage, and the budget keeps holding the
highest cost. A provider that used more than its decision allowed is charged for what it used, and the broker
ends the lease.

| Refusal | Cause |
|---|---|
| `capability_replayed` | This decision already served an attempt, even one that got nowhere |
| `unresolved_attempt` | An earlier attempt at this request may have been answered. Reconcile it first |
| `already_answered` | This request has its answer. Ask with a new request |
| `attempt_superseded` | Recovery ended this attempt in the meantime. Its late answer is not used |
| `provider_busy` | A call that was given up on has not ended yet. There is never a second one beside it |

A retry is a new attempt with a new decision, so it takes its amounts from what is left in the lease.
Nothing here retries by itself.

An answer that arrived and may not be used is quarantined: the attempt keeps its size and digest, and its text is
dropped.

### After a crash

`Recovery(gateway).recover(now)` ends attempts whose deadline has passed. It never asks a provider and never
redeems anything. Run it at each start, and any time after. Running it twice changes nothing.

| Last stored state | Becomes | Usage |
|---|---|---|
| `CREATED`, `RESERVED`, `AUTHORIZED` | `CANCELLED` | 0, because no provider was asked. The hold is released |
| `COUNTING` | `CANCELLED` | Unknown. It never generated, but the provider may have seen the prompt |
| `GENERATING` | `INDETERMINATE` | Unknown, also if a reply had already arrived |
| Any end | Unchanged | The broker and the budget are told if they had not been |

An attempt before its deadline is returned as `waiting`. After a deadline, recovery can reject a future reply
while the provider process still runs. In this case the attempt remains in `waiting` and the broker retains
the executor's hold. Use `stopped=True` only with evidence that the earlier process exited. The original
supervisor can also report that its own call returned. A recovered attempt with possible generation stays
non-retryable until usage is reconciled, even when the previous provider has stopped.

`reconcile(attempt, usage, evidence, now)` replaces an unknown usage, once. The same again changes nothing, and
anything else is `conflicting_settlement`. A bill is not proof of process exit. If the broker still has an
unconfirmed executor, reconciliation refuses. A conflicting settled budget also refuses before writing usage.
Like `Budget`, this remains a trusted-host operation. A signed reconciliation statement needs approval under #5.

`account()` lists each allowed decision exactly once, from the broker's own receipts: settled, unknown with the
most it can have cost, or never begun. `metrics_payload` turns an ended attempt into a report for #40, with
`missing` for what is unknown.

## Measuring answer overhead (#234)

The gateway reopens each pinned blob in the final render. A request can reuse decoded lines and verified
spans when those bytes are identical and its principal, purpose, audience, epoch, clock, evidence digest
and workspace scope still match. The cache is request-local and bounded to 2 MiB of estimated storage,
eight blobs and 128 spans. It holds no authorization decisions. Every render recomputes engineering evidence
and checks current grants while holding the policy and ledger locks. A changed scope uses the ordinary reader.

This offline benchmark measures the mock answer path. Use identical seeds and sizes for both readers, and run
with and without `--cold-views`. Cold here means the workspace views are cleared before each question.

```bash
PYTHONPATH=src python3 -m gateway.benchmark --queries 100 --symbols 100 --seed 234
PYTHONPATH=src python3 -m gateway.benchmark --queries 100 --symbols 100 --seed 234 --no-fact-reuse
PYTHONPATH=src:tests:tools python3 tests/answer_context_parity.py 1000 --seed 234
```

The JSON report includes p50, p95 and p99 latency by stage, peak RSS, citation fact reuse and output digests.
Stage durations can overlap. The parity replay compares both readers across policy and evidence changes.

## From a question to an answer (#158)

`Answerer.answer(session, question)` answers a pinned engineering question (#144), or says why it does not.
[`question`](../../schemas/inference/question-1.0.0.json) holds the query, the token limits and a nonce. Who asks,
and with which permissions, comes from the host in `Session`, and never from the question.

1. `engineering_query` finds the evidence and checks its pinned revisions and live rights for a local model.
2. Conflicting evidence ends it here, and so does stale evidence, unless the question is about a change.
3. Each cited place becomes one passage, with its state, such as `stale`, for the model and the reader. Its text is read from the pinned blob, and its digest is checked again.
4. The packer identifies mandatory evidence before applying the 64-passage limit. It groups both sides
   of a change and retains cited definitions, claims, rules and qualifications. A one-sided change
   requires readable coverage of the opposite pinned revision. The pinned tokenizer and template count
   the complete prompt after reserving output tokens. If a mandatory group cannot fit, inference is skipped.
5. The caller spends a `read_context` capability (`e04`) for exactly this evidence.
6. The broker decides on exactly this request, and the gateway makes one attempt, as described above.
7. The reply must be one JSON object of [closed form](../../schemas/inference/statements-1.0.0.json). Each quote must
   stand in the passage it names, character by character. One bad quote drops the whole answer.
8. The evidence is asked for again, with live rights, and those rights are held until the answer is made.

```bash
PYTHONPATH=src python3 -m gateway ask src/gateway/examples/question.json
```

```bash
PYTHONPATH=src python3 -m gateway demo
```

Both use the invented Core and OS of `engineering_query` and a mock that copies lines from its prompt. `ask` exits
with 0 for an answer, 3 without one, and 2 if the file cannot be read.

| Mode | What is shown |
|---|---|
| `answered` | Statements, each with quotes, file and lines. The reason is `quotes_match` |
| `retrieval_only` | What was found, marked as not answered by a model. Only if the question asked for this fallback |
| `abstained` | Only the reason |

| Reason | Cause |
|---|---|
| `evidence_conflicts` | Something speaks for it and something against it. No fallback either |
| `evidence_stale` | A rule, a dependency of a claim or its evidence is outdated, expired, replaced or withdrawn. No fallback either |
| `evidence_state_unknown` | The evidence has a state that this pipeline does not know. No fallback either |
| `evidence_incomplete` | A mandatory group is missing or the opposite revision could not be checked |
| `evidence_too_large` | A complete mandatory group exceeds the passage or token budget |
| `nothing_to_quote` | No cited place has text |
| `stale_answer` | The evidence is not the same when asked for again: a right, revision or claim has changed |
| `citation_mismatch` | A blob no longer has the lines that were cited |
| `invalid_statements` | The reply is not the agreed object. It is not repaired |
| `model_abstained` | The model said that the passages do not answer the question |
| `unknown_passage`, `quote_mismatch`, `quote_too_short` | A quote cannot be found where it is said to stand |
| `statement_beyond_quote` | A number, or a name written like code, that is not in the statement's own quotes |
| `unexpected_tool` | A tool was proposed. None is offered here, and none is run |

Any other reason comes unchanged from `engineering_query`, the trust gate, the broker or the gateway.

**A quote that matches is not support.** It shows that the words stand there. Whether the statement follows from them
is not judged, so every record says `support: not_checked`. "There is no limit of 64" passes with the quote `limit(64)`.

[`inference.answer`](../../schemas/inference/answer-1.0.0.json) is kept for replay: digests of question, evidence,
passages, statements and reply, the model's build, tokens and times. It has no text, repository or path. The same
question on two equal hosts gives the same record, apart from `milliseconds`:

```bash
PYTHONPATH=src:tests python3 tests/answers_measure.py 100
```

The replay checks every emitted quote against independent fixture bytes and reports the exact repository
revisions it cited. It labels statement support as `not_checked` for the legacy response contract.
The demo also withdraws the pinned Core base after the model replies and verifies abstention.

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

A provider is bound to the identity, adapter and transport installed at construction. Counting and generation
require that same model name and backend. A changed identity or replaced offline script transport stops the
request before the next provider call. The gateway reports a stable reason without retaining provider text.

The replies are written from the upstream documentation, not recorded from a server. They show how the gateway
reacts, not how a server behaves.

Before any of these is enabled: authorization, a transport with a fixed address and no redirects, a launcher
with the checks above, a recorded comparison of counted and used tokens, and a change to `Gateway`.

## Limits

- The evidence is found again before an answer is shown, so a question costs about twice the retrieval.
- All evidence gets the class `internal`, whatever its audience, so a hosted route refuses it.
- `desk.py` signs with keys derived from public names. It is an example of a host, and must never become one.
- Digests of a short prompt or answer can be guessed. Treat receipts as sensitive as the prompt.
- The gateway trusts the labels it gets. Whoever reads a source must label it correctly.
- Python cannot end a thread. A provider that ignores the stop for 0.5 seconds is given up on, but keeps running
  until its process ends. The attempt then says `provider_stopped: false`, and the broker is not told that it stopped.
  A real backend outside this process would need a way to stop it, which does not exist here.
- `recover` with `stopped=True` tells the broker that the call has ended. For a mock that is true once its process has.
- The settlement reports `cpu_seconds` as 0, because the gateway starts no process. Nobody measured the provider.
- Whole-second clock for deadlines, with a limit on real time as well.
- Two gateways must not share one ledger connection between threads.
- Tool arguments are flat: text, whole numbers from 0, and yes or no.
