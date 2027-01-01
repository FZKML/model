# One-checkpoint training rehearsal (#267)

Run from the root of Model with its locked Python dependencies.

```sh
python3 docs/specialization/rehearse_training.py --method all --curriculum both
python3 tools/run_tests.py test_training_runner test_federated_adapters
python3 tools/check.py
```

The rehearsal executes six plans for the same synthetic backbone: SFT, LoRA,
and QLoRA with uniform and phased sampling. They share the original checkpoint,
tokenizer, template, runtime, and evaluation protocol. Each plan records an
exact optimizer configuration, seed, batch size, accumulation, sequence limit,
resource ceilings, and its #171 candidate configuration. LoRA and QLoRA also
pin the adapter rank, modules and quantization configuration from that candidate.
The toolchain lists proposed versions, artifact digests and licences for
PyTorch, Transformers and PEFT. They are fixture pins. The repository's locked
dependencies are sufficient to run the rehearsal.

## Binding the data and comparison

The runner uses the accepted #171 synthetic dataset and study to reproduce the
exact protocol before issuing a run manifest. It verifies the split assignment,
current dataset, preprocessing and public exposure evidence. The run pins the
train roster, rights records and schedule by digest. It sends only a scheduled
batch digest into checkpoint construction. Validation/test items and answers
never enter the batch. The deterministic sampler rotates across families
within each task and reserves a general-engineering item in each phase.
Uniform and phased schedules have the same maximum steps and batch size.

For a proposed experiment, preregister the exact same base, retrieval, prompt,
tools, train/holdout lineage, seeds and resource budget before comparing
training methods or sampling phases. Select targets only after the frozen
retrieval/tool baseline leaves a repeatable gap. Route real held-out results
through #37 custody and the S21/S22 comparison protocols in #172 and #264.
Require per-domain results, retained general capabilities and absolute safety
gates. Record elapsed cost and unsuccessful attempts within the experiment
budget. The public rehearsal reports sampling counts and scripted checkpoint
usage. Independent custody and actual model-quality measurements remain
separate.

## Resume and withdrawal

The scripted trainer contributes a pinned per-step resource ledger. A sealed
checkpoint binds the parent envelope, run, batch digest, step number, cumulative
usage, model proxy, optimizer proxy, and RNG proxy. The caller retains the
last committed checkpoint digest alongside the canonical prefix. On restart
the runner rebuilds every expected record using the pinned schedule and
script. A substituted state, shortened prefix, stale step, duplicate write,
changed batch, or wrong previous digest is rejected. Two local writers with
the same expected head cannot append twice. External storage still needs an
atomic single-writer receipt and authenticated current head for an operational
runner.

A simulated interruption just before commit preserves the previous prefix.
Continuing from the same clock, journal and script reproduces the uninterrupted
checkpoint bytes. The resource ledger accounts only for committed scripted
steps. A real device runner would need separate accounting for reserved,
spent and indeterminate work before automatic replay could be considered.

The rehearsal checks the current dataset, policy epoch, model/toolchain pins
and per-source rights before and after each scripted step. A withdrawal can
invalidate any planned source, derivative artifact, decision, or previous
checkpoint. A stale or revoked run cannot add a checkpoint or resume from its
old head. A report records the stop reason and keeps the frozen baseline route.
The separately governed publication path handles disposal or quarantine of
derived real artifacts. No optimizer buffers, training bytes or hidden
evaluator answers are stored in the rehearsal.

## Federated evidence

The optional LoRA/QLoRA step accepts a synthetic receipt for the exact run,
round number, base, seed, split, adapter target, and oracle identity. It checks
the declared site roster, rank cap, weight, scaling, and train/holdout pins.
The training configuration's target code is recorded alongside the oracle's
native target name. The receipt pins the exact represented dense and stacked
results, which must agree. The focused integration test obtains those
results directly from S11's #262 rational oracle. Per-factor averaging does not
satisfy this contract. The runner consumes the evidence digest and does not
implement an aggregation engine. Distinct local digest handles alone cannot
prove cross-site disjointness. An authorized study still needs #241 overlap
evidence and any applicable #261 representation and privacy review.

## Decisions for a real runner

The implementation can instantiate only the scripted trainer. The proposed
optional Python backend would have to resolve approved, pinned wheels for
PyTorch, Transformers, and PEFT in an isolated installation, with no automatic
network or artifact acquisition. Pin code imports, tokenizer/template identity,
model and artifact licences, checkpoint format, optimizer and random state,
deterministic device flags, and exact driver/version constraints. Separate
the base parameters, optimizer state and adapter outputs. Recheck CPU/GPU,
memory, storage, token and cost limits against the exact approved host and
lease. Stop and record uncertainty on an interrupted lease or admission
failure.

Before activation, obtain the owner's signed scope for artifact acquisition,
fine-tuning rights, compute and execution, a current #162/#236 pilot decision,
S25's rights-safe curriculum, and an independent evaluator and qualification
packet. The #43 ledger owns promotion. This rehearsal preserves
`training_authorization: NOT_OBTAINED`, `independent_acceptance: NOT_OBTAINED`,
and `authority: NONE`.
