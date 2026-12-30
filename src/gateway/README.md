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
5. The attempt is stored, then its highest cost is held in the budget (#40), if there is one. Only then is the
   broker's decision (#20) for this request redeemed, once.
6. The rights engine (#9) allows every source now: `rag` for a local route, `external_inference` for hosted.
   A hosted request also spends its export capability.
7. The provider counts the prompt tokens. **This is the first time it sees the prompt**, so the receipt says
   `provider_called` from here on. Prompt plus largest answer must fit the context, the tokens and the
   highest cost allowed. Nothing is truncated. A request that does not fit has still used its decision.
8. The provider answers once. Lease, model revocation and the time limit are checked at each step, and every
   0.2 seconds while it reports no step. That holds for counting too.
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

An attempt before its deadline is returned as `waiting`, since its process may still run. If the process is known to
have ended, `stopped=True` does not wait. If that was wrong, the late answer is refused, not used twice.

`reconcile(attempt, usage, evidence, now)` replaces an unknown usage, once. The same again changes nothing, and
anything else is `conflicting_settlement`. **It does not check who says so**, like `Budget` itself: only the host
with the governance store can call it. A signed statement for it needs a row in the authority matrix of #5.

`account()` lists each allowed decision exactly once, from the broker's own receipts: settled, unknown with the
most it can have cost, or never begun. `metrics_payload` turns an ended attempt into a report for #40, with
`missing` for what is unknown.

## From a question to an answer (#158)

`Answerer.answer(session, question)` answers a pinned engineering question (#144), or says why it does not.
[`question`](../../schemas/inference/question-1.0.0.json) holds the query, the token limits and a nonce. Who asks,
and with which permissions, comes from the host in `Session`, and never from the question.

1. `engineering_query` finds the evidence and checks its pinned revisions and live rights for a local model.
2. Conflicting evidence ends it here, and so does stale evidence, unless the question is about a change.
3. Each cited place becomes one passage, with its state, such as `stale`, for the model and the reader. Its text is read from the pinned blob, and its digest is checked again.
4. Room for the answer is set aside. Then whole passages are added while they fit. A definition, claim, rule, or
   either side of a change that does not fit ends it. Anything else is left out, and the number is shown.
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
PYTHONPATH=src python3 -m gateway demo --typed
```

Both use the invented Core and OS of `engineering_query` and a mock that copies lines from its prompt. `ask` exits
with 0 for an answer, 3 without one, and 2 if the file cannot be read.

The typed demo exercises verified facts, literal quotations, and interpretations against the same pinned synthetic
revisions. To replay 100 typed requests on each of two fresh desks and resolve every displayed quote against the
fixture files, run `PYTHONPATH=src:tests python3 tests/answers_measure.py 100 --typed`. The report records agreement,
citation resolution, support labels and p50/p95 orchestration overhead. It is an offline pipeline measurement.

| Mode | What is shown |
|---|---|
| `answered` | Statements, each with quotes, file and lines. The reason is `quotes_match` or `typed_support_checked` |
| `retrieval_only` | What was found, marked as not answered by a model. Only if the question asked for this fallback |
| `abstained` | Only the reason |

| Reason | Cause |
|---|---|
| `evidence_conflicts` | Something speaks for it and something against it. No fallback either |
| `evidence_stale` | A rule, a dependency of a claim or its evidence is outdated, expired, replaced or withdrawn. No fallback either |
| `evidence_state_unknown` | The evidence has a state that this pipeline does not know. No fallback either |
| `evidence_too_large` | The required passages exceed the passage cap or the exact token budget |
| `evidence_incomplete` | A required citation, comparison side, or proof of readable coverage is missing |
| `nothing_to_quote` | No cited place has text |
| `stale_answer` | The evidence is not the same when asked for again: a right, revision or claim has changed |
| `citation_mismatch` | A blob no longer has the lines that were cited |
| `invalid_statements` | The reply is not the agreed object. It is not repaired |
| `model_abstained` | The model said that the passages do not answer the question |
| `unknown_passage`, `quote_mismatch`, `quote_too_short` | A quote cannot be found where it is said to stand |
| `statement_beyond_quote` | A number, or a name written like code, that is not in the statement's own quotes |
| `statement_contradicted`, `statement_insufficient` | A typed statement conflicts with its inputs or cannot be established. The gateway abstains |
| `unexpected_tool` | A tool was proposed. None is offered here, and none is run |

Any other reason comes unchanged from `engineering_query`, the trust gate, the broker or the gateway.

A gateway prompt holds at most 64 complete passages. The packer identifies required roles and pairs both sides of each
change in the full authorized result. A rename uses reciprocal subject links at the requested base and head. A true
addition or deletion needs readable indexed coverage on the opposite revision. A result marked as truncated upstream
cannot establish a complete comparison. The gateway counts the exact template, including all retained qualifiers, with
space reserved for the reply. The gateway refuses inference if the required context cannot fit. A caller that requests a
retrieval-only fallback can see up to 64 freshly authorized passages, with incomplete mandatory evidence identified.

### Typed statement support (#233)

The version 1.0 reply stays readable, and its replay still marks support `not_checked`. Set
`Session.typed_statements` to advertise [reply 1.1](../../schemas/inference/statements-1.1.0.json).
It accepts literal quotations, unverified prose, or a structured claim with no provider-written sentence.
One incorrect or insufficient typed claim withholds the answer. The receipt captures that decision.

| Statement | Authority for the result |
|---|---|
| Quotation | The characters are at the cited location |
| Unverified interpretation | The provider's prose with checked quotations |
| Verified fact | Pinned query metadata or a parsed normative declaration at the cited location |
| Deterministic conclusion | The current result of a bound #170 recipe, including its scope and checker assumptions |
| Contradicted | A checked value disagrees, or the bound recipe refutes or disputes the claim |
| Insufficient evidence | The inputs cannot establish the exact claim |

Built-in facts cover an indexed definition, its build activation, a Core-to-OS dependency pin's alignment,
and a parsed interval or parameter. Fact claims cite complete passages. A numeric declaration keeps its
value, units and stage. A dependency claim names the compared repository and its requested commit.
A matching dependency pin establishes revision alignment and an interval establishes what the pinned
specification declares.

A host may register a `RecipeBinding` for the signed-in session. It supplies a sealed #170 proposal and
the evidence desk. Its mapping ties every proposal input digest to a pin over the exact authorized
quote, repository, revision, path, blob and line range. An offer is advertised only when all of its
complete cited passages fit in the prompt. The model selects an offer using its digest. The gateway
revalidates the query, checks the exact source pin and checker subject revision, and runs the existing
recipe while the rights are held. Withdrawn records, unsupported predicates, contradictory results and
missing checker assumptions withhold the typed statement. The displayed sentence is rendered from the
verified claim and scope.

[Replay 1.1](../../schemas/inference/answer-1.1.0.json) binds the claim, scope, evidence and checker
by digest. It records the verification outcome and the elapsed typed-check time. It keeps the legacy
receipt unchanged when no typed verification ran. Results retain producer-only status.

The public Core reference describes an exact synthetic three-client round, arithmetic conformance,
a candidate proof backend and synthetic privacy accounting. The OS reference describes pinned imports
from Core and distinguishes the QEMU stub harness from a hardware result. The gateway's synthetic
tests exercise those scope distinctions and use the registered #170 checkers. Neither reference
repository is needed at runtime.
[Core reference at d36ba11](https://github.com/FZKML/fzkml/blob/d36ba11e0034812ae62791ea96c609a1b80c79cc/README.md)
[OS reference at d3dd0d5](https://github.com/FZKML/fzkml-os/blob/d3dd0d56a4e8dd07b4abb4d45cde3720b030bacc/README.md)

To see a typed fact with the offline mock:

```bash
PYTHONPATH=src python3 -m gateway ask --typed src/gateway/examples/question.json
```

[`inference.answer`](../../schemas/inference/answer-1.0.0.json) is kept for replay: digests of question, evidence,
passages, statements and reply, the model's build, tokens and times. It has no text, repository or path. The same
question on two equal hosts gives the same record, apart from `milliseconds`:

```bash
PYTHONPATH=src:tests python3 tests/answers_measure.py 100
```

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

### Offline performance and replay

Run `PYTHONPATH=src python3 -m gateway.benchmark --queries 120 --seed 234`
for p50, p95 and p99 on the seeded Core/OS demo. The benchmark uses the real local
rights and evidence paths with the existing copying provider. Stable workload and
visible-result digests allow comparison of runs. Stage timings overlap. RSS is
Linux process peak and includes the synthetic desk.

For matched 100-question trials, use `--queries 100 --symbols 100 --seed 234`.
The default prewarms scoped workspace views. Use `--cold-views` to rebuild those
views on every question while keeping the same initialized mock host and policy
session. `--no-fact-reuse` selects the existing stage-local citation reader.
Orchestration excludes the measured mock provider count and generation calls.
The report includes template counting, context assembly, pipeline stages and
the peak estimated footprint of the request-local citation cache.

Run `PYTHONPATH=src python3 -m gateway.benchmark --parity --queries 1000` to
compare evidence revalidation with full recomputation. The fast replay rebuilds
the payload from the pinned query, current scoped views, citations, policy and
clock. When that payload matches, it reuses the already validated envelope.
`Answerer.full_recomputation` also regenerates the envelope for comparison.

Before rendering, the gateway holds fresh permissions for the output and checks
that neither the evidence workspace nor either policy connection changed after
replay began. A change runs replay again with the live rights held. A request can
reuse a verified span only at the same clock, participant scope, policy epoch and
registered workspace revision. Its sealed evidence binds the source and grant
revisions. The rendering boundary reopens every used blob and requires exact
byte equality before using a previously verified span. A changed scope starts
fresh verification. The cache accepts at most eight blobs, 128 spans, and two
MiB of estimated footprint. Authorization is checked live and never cached here.
