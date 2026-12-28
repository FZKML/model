# First local model pilot (#162)

**Not run. No model is chosen, approved or present, and nothing in this repository can start one.** This page says what has to
be true before a first comparison, how to rehearse it today, and what people have to decide and change to turn it on.

## Rehearse it today

```bash
python3 tests/pilot_support.py missing      # nothing collected: every gap by name
python3 tests/pilot_support.py preflight    # everything present, all of it invented
python3 tests/pilot_support.py rehearse     # recorded answers, cold and warm
```

`preflight(plan, material, verifier, now)` changes nothing, and gives the same bytes for the same input.

| Status | Meaning | Who acts |
|---|---|---|
| `REHEARSAL_ONLY` | Every check is settled. Recorded answers may be used once | Nobody yet |
| `UNKNOWN` | Something is missing. Its code says what | Whoever has to supply it |
| `DENIED` | Something is wrong, expired, revoked or refused | Whoever writes the next plan |

No status means "ready to run". `authorizes_activation` can only be false, and a permission can only say `rehearsal`.

## What is checked

| Check | Settled when | Typical refusal |
|---|---|---|
| `plan` | Current, under the current policy, and no stop is open | `plan_expired`, `stale_policy_epoch`, `stopped` |
| `host` | A policy owner approved exactly this host, it is not expired, and its measurements (#22) are named | `host_expired`, `host_mismatch`, `host_not_qualified` |
| `sources` | Each passage may be given to a model (`rag`, #9) | `rights_missing`, `revoked` |
| `review` | Independent, for this plan, by nobody who proposed, built, uses, approved or permitted it | `reviewer_not_independent`, `review_missing` |
| `permission` | Signed by a policy owner for this plan, and unused | `permission_mismatch`, `permission_replayed` |
| `manifest` | Complete, consistent, attested by its builder, and the planned build (#11) | `build_mismatch`, `manifest_mismatch` |
| `revision` | Exactly the files of one published commit. A converted build is traced to its base | `revision_mismatch`, `not_the_candidate` |
| `tokenizer` | Tokenizer and template are the planned ones, and the build has a template | `tokenizer_mismatch`, `template_mismatch` |
| `quantization` | The planned precision, made from the weights of the named base | `precision_mismatch`, `quantizer_mismatch` |
| `engine` | Every package pinned by version and digest, and the host holds exactly that | `engine_not_locked`, `runtime_drift` |
| `capacity` | The planned context, sequences and batch fit, calculated again here (#161) | `capacity_exceeded`, `capacity_unassessed` |
| `rights` | Each file of the build may be stored (#9) | `rights_missing` |

An engine lock is one JSON document: `{"runtime": digest, "packages": [{"name", "version", "digest"}]}`, sorted by name.

## The runner

`LocalRunner` is where an engine would go. Each of its methods raises `execution_disabled`, and no setting changes that.
`rehearse` accepts exactly the class `RecordedRunner`, spends the permission, and gives every arm the same requests.

- Requests are `inference.request` records of the gateway (#19), so #158 can hand over the same ones. Two arms are equal
  if everything but profile and nonce is equal.
- Build, tokenizer, template, engine, lock and host must be the same at loading, counting and answering.
- A failed answer stays failed. No other model answers instead, and nothing is tried twice.
- The report holds digests, counts and codes. A message from the engine is dropped, because it can quote a prompt.

## Decisions that only people can make

| Decision | Who | Why it is open |
|---|---|---|
| Which small general model, which coding model, at which commit | Owner | Candidates are in [`docs/models/`](../../docs/models/README.md). None is approved |
| May we use them, and may we *run* them | Rights reviewer (#9) | The rights operations cover storage, `rag` and commercial use, but none names running a model's weights |
| How may an unqualified model run at all | Policy owner (#19, #11) | See below |
| May the files be fetched, and by whom | Acquisition approver (#10) | No order exists |
| Which host, and is it qualified | Owner, security (#22) | No host has been measured |
| Which prompts, and who holds the answers | Evaluation owner, custodian (#37, #38) | Tasks written by the authors can show faults in the setup, not quality |
| Limits on time, money and review effort | Owner | Placeholders in the synthetic plan |

**The gateway cannot accept a public model today, even with everything above.** It calls `Verifier.qualified`, which needs an
independent qualification and completely disclosed training data. A first pilot comes before any qualification, and publishers
seldom disclose their training data completely. Whoever owns the policy has to choose: a separate and narrower rule for pilots
(proposed: public or synthetic prompts only, no tools, no use of the answers, a short expiry), or no pilot with such models.

## The activation change

A separate pull request to #19, by a person or session that did not write this one's review. This page does not authorize it.

1. Record the decisions above, and update the policy epoch if the policy changes.
2. Acquire the files through #10. Check each header and digest, seal the manifest, and have the builder attest it.
3. Build the engine image from the lock. Record the digest of what is installed, and have the host approved for exactly that.
4. Measure the layout of each build on that host with one short prompt, and replace every estimate in `metrics.layout`.
5. Add a permission kind for a real run, as a new schema version. `rehearsal` permissions stay useless for it.
6. In the gateway, add a provider for one loopback address, with the launcher rules in
   [its README](../gateway/README.md#backends), behind the narrower rule. Default: off.
7. Run the hostile tests of the gateway against that server, with the network cut.
8. Repeat the preflight on the day. Reviewers sign that exact plan. Then run it once.

| Role | Reviews |
|---|---|
| Machine learning | Builds, tokenizer, template, precision, same work for every arm |
| Security | Engine image and lock, launcher, network cut, isolation, logs |
| Rights | Files, passages, use of the answers |
| Evaluation | Prompts, custody, grading, what may be concluded |

No reviewer may share a controller with an author, builder, owner of the permission or operator.

## Stop and roll back

Stop at once if: the identity changes, a connection is attempted, memory passes the calculated peak or the host swaps, a counted
and a used number of tokens differ, private text appears in a log, or any approval is withdrawn.

1. Open a stop in the governance store. It refuses every new call and every new preflight.
2. Kill the engine process and wait until the host shows that it is gone.
3. Revoke the permission and the host approval. Keep receipts. Keep raw logs on the host.
4. Revert the activation change. The gateway then accepts only mock providers again, and nothing else depends on the pilot.
5. Remove the model files if their rights were the reason, and record it through #10.

A stopped pilot is reported as stopped, with every failed attempt. It is not repeated under the same permission.

## What the pilot would compare

| | |
|---|---|
| Arms | Search only, small general model, coding model |
| Same for all | Prompts, passages, order, longest answer, time limit, sampling, host |
| Cold | Engine stopped and file cache empty before each start. At least 5 starts |
| Warm | Loaded, after 3 answers that are thrown away. At least 30 answers for each prompt length |
| Order | Arms alternate, in an order drawn from a recorded seed |

| Measure | How | Where |
|---|---|---|
| Latency | Request sent to answer complete, and to the first token. Median and p95, cold and warm apart | `metrics.attempt` stage `inference` |
| Tokens per second | Output tokens ÷ time after the first token, of the same attempts | `serving.generation_milliseconds` |
| Peak memory | Highest of the engine process and the accelerator, read on the host | `usage.peak_memory_bytes`, `serving.accelerator_memory_bytes` |
| Citation validity | Citations that point to a given passage and quote it exactly ÷ all citations. The search-only arm sets the bar | Check of #158 |
| Cost per verified result | All attempts, failures and reviews ÷ results that an independent verifier accepted | `summarize` in [#40](../observability/README.md) |

Before the first prompt, write down the number of prompts, the smallest difference that would matter, and what each outcome
would lead to. A pilot of this size can show that a setup works and what it costs. It cannot show that a model is good.

**Every number above is still missing.** Rehearsals report `measured: null`.
