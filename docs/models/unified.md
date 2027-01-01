# Single-checkpoint orchestration interface

This versioned interface is the routing boundary for S25–S30. A
[`routing.unified_plan` 1.0.0](../../schemas/routing/unified_plan-1.0.0.json) pins one local
`inference.profile` and `model.manifest` by digest, along with the exact build, tokenizer, template,
backend and served name. Each stage inherits those pins. A new profile or adapter requires a new plan.

## Construct and inspect a plan

1. Call `routing.unified.compile_plan(profile, manifest, scope, stages, budget, ...)` with verified
   records. The plan binds the principal, declared purpose, lease, policy epoch, expiry and permitted
   sources, evidence digests and tool identifiers. It contains no prompts, answer text or instructions.
2. Assign each stage a declared domain. `software_engineering`, `rust`, `python`, `defensive_security`,
   `cryptographic_api`, `zero_knowledge`, `secure_aggregation`, `federated_learning`, `mathematics` and
   `os` map to work types in the existing specialist book. The specialist classification is pinned
   by the book digest. It does not choose a checkpoint.
3. Give each stage explicit dependencies and required evidence digests. A stage either names its
   registered deterministic tool or reserves an allowance for one generation. A plan accepts up to
   16 stages. Duplicate identifiers, missing edges, cycles, scope expansion, and sums over the plan
   budget fail closed. Tools use their separate host and broker resource limits.

## Run with existing authority

Call `trace(...)` to identify ready stages and inspect [`routing.unified_trace` 1.0.0](../../schemas/routing/unified_trace-1.0.0.json).
Pass the trusted runtime's current time, epoch, gateway receipt ledger, and `permit(scope, stage, now)`.
The permit implementation must enforce the current lease, rights, purpose, source revisions and evidence
availability. Stage readiness does not grant authority. The host still obtains broker authorization,
checks live permissions at the point of use and reserves each slot once. Plans and traces do not supply a
persistent scheduler, retry journal or trust store.

- Run a tool in its existing authorized adapter. Supply a `ToolObservation(tool, result_digest, evidence)`
  from that adapter, or use a null result for abstention. Stage tool names refer to bounded contracts for
  inventory, policy or conformance evidence, aggregation accounting and exact arithmetic.
- Build the normal `inference.request` for a ready model stage with the original profile, declared sources,
  fixed sampling, stage output cap and `nonce(plan, stage_id)`. Offer zero model-directed tools. Ask
  `generation_budget(...)` for the broker ceiling and use it in the existing #19/#20 gateway and broker
  calls. The gateway counts the final template and checks the ceiling before it generates. Supply the
  original request, receipt and resolved evidence as a `Generation`. The trace checks the stored receipt
  against the exact stage, profile, build, backend, lease, epoch and budget.
- Recheck authorization and evidence through the live permit at render. An unavailable or withdrawn input
  suppresses the affected result and blocks its descendants. Authorized independent stages can remain
  visible. Trace `completed` identifies a supported execution observation. Use #238's context sufficiency
  and #233's statement verifier to decide what an answer can assert. Neither trace completion nor a digest
  proves a generated conclusion. Recovery and durable execution remain with their existing owners.

## Compare the three arms

The deterministic arm uses the tools. The single-checkpoint arm adds its bounded model stages under the
same plan and budget. The future specialization arm is `unassessed` and calls no provider. The synthetic
gateway emits scripted observations. These timings describe the harness and cannot qualify a model.

```bash
python3 tools/run_tests.py test_routing_unified
PYTHONPATH=src:tests:tools python3 benchmarks/routing/unified.py --plans 24
```

The 24 mixed-domain cases exercise two generation stages on one exact mock checkpoint. The report records
plan-set identity, outcome counts, timing and peak process RSS. Producer records keep independent acceptance
at `NOT_OBTAINED`.
