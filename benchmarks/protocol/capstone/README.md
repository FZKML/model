# Synthetic federated-round engineering capstone

The user objective is to review a privacy-preserving federated ML round and prepare a supervised repair for its weighted-sum helper. The runner composes existing interfaces on disposable synthetic Core, OS and patch fixtures. Each case produces a sealed `capstone.report` and an optional set of addressable evidence receipts. The issue's machine-readable dependency inventory is in [readiness.json](readiness.json).

## Evidence flow

1. Reuse #242's pinned Core/OS import fixtures. Fetch the OS dependency declaration and matching Core definition through engineering query with live local-model retrieval and RAG rights. Resolve each citation against the exact tree and blob, check it against the authored source oracle, and run the existing quote checker. The quotations establish what the synthetic files say. They establish no numerical or security conclusion about production Core or OS.
2. Use #256 to bind one declared checkpoint, tokenizer, template and backend to a typed task plan. The plan binds the source evidence, allowed tools and one bounded generation slot. The deterministic trace disables generation. The mock trace uses the same checked receipts and adds the broker-authorized gateway observation. Its scripted reply proposes a single inert repair intent. The intent carries no path, commands or write authority.
3. Reuse #263's update checker and #29's integer aggregate reading. Check weight and identity metadata, then compare the encoded result to an independent exact rational and nearest-even rounding. Validate the synthetic privacy case with #28's observer and accounting assessor. A consistent privacy fixture gives no guarantee about a real release.
4. Compose the crypto, zkML and aggregation adapters only in the explicit pinned-draft rehearsal. Check the recorded API/key policy, the proof statement tied to this fixture's commitment, and the round's contribution set, reservation and threshold. The zkML oracle represents the same scalar weighted arithmetic with normalized fixed-point weights. The round stops at recorded completion. No release report is manufactured.
5. Present a host-authorized repair for the synthetic weighted-term addition helper through #145. The broker and existing patch preflight authorize the exact fixture edit in a disposable copy. The bundle records the exact diff, before and after mock-worker evidence and cleanup outcome. The before/after outcomes are scripted. The capstone computes the numerical result separately and runs no proposed Python source. A simulated interruption calls the existing recovery API and verifies idempotent cleanup.
6. Ask #24 for a decision on the proposed base with no independent acceptance. The bundle always withholds release and records `NOT_OBTAINED`. The reviewer receives the exact source pins, task plan, proposed patch, scope of arithmetic and recorded proof evidence, and the unresolved privacy and release decisions.

The threat model includes stale or revoked source rights, forged or stale metadata, a malformed contribution, unsupported model intent, an edit outside its lease, weakened tests, and an interrupted worker. Actual cryptographic operations, training, live inference, software deployment, and real release authority are outside this rehearsal. The dedicated #258 AppSec dependency remains pending review-domain registration. The baseline uses the existing defensive ML and patch gates.

## Run

From the repository root with its pinned test dependencies installed:

```sh
python3 tools/run_tests.py test_capstone
PYTHONPATH=src:tests:tools:benchmarks python3 -m benchmarks.protocol.capstone --smoke
PYTHONPATH=src:tests:tools:benchmarks python3 -m benchmarks.protocol.capstone --deterministic-only
PYTHONPATH=src:tests:tools:benchmarks python3 -m benchmarks.protocol.capstone --evidence-dir capstone-evidence > capstone-report.json
PYTHONPATH=src:tests:tools:benchmarks python3 -m benchmarks.protocol.capstone --measure > capstone-measured.json
python3 tools/check.py
```

On an execution host that restricts temporary Git repositories, point `TMPDIR` to an authorized writable temporary directory. The report retains targets, failures and model-call counts. The baseline contains 12 review-bundle variants and 25 negative controls. A ready bundle is suitable for review. It grants no authority. The model comparison shares the exact plan, gates and patch proposal so the additional mock generation is the only arm difference. Timings are local synthetic replay wall time and process high-water RSS.

## Pinned draft rehearsal

In an isolated local checkout of the capstone, compose the three exact draft heads listed in the [readiness matrix](readiness.json). Keep the original PR branches and `main` untouched. Run:

```sh
PYTHONPATH=src:tests:tools:benchmarks python3 -m benchmarks.protocol.capstone --draft-rehearsal --evidence-dir capstone-draft-evidence > capstone-draft-report.json
```

The runner checks that the listed objects are ancestors and that the adapter paths match the pinned draft revisions. It adds seven controls for revoked keys, mismatched purposes, wrong statements or commitments, stale round context, repeated contributions and insufficient shares. The matrix preserves draft status even after a successful rehearsal. Actual provider activation, independent acceptance, DCO certification and release authorization remain separate decisions.
