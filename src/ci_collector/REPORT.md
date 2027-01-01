# Reports that can be made again (#26)

`save` collects runs from public metadata and writes a recording. `replay` makes the same report from the
recording, offline and byte for byte. A report lists **every attempt**, so a green retry never hides the failure before it, and a
run that could not be collected is listed with the reason.

```bash
PYTHONPATH=src:. python3 -m ci_collector.report save runs.jsonl FZKML/model 51594820584 51842199918
```

```bash
PYTHONPATH=src:. python3 -m ci_collector.report replay runs.jsonl
```

- The recording keeps the metadata fields used for replay. It drops workflow file bodies and retains only
  the normalized Rust channel from a toolchain file. Actor and app names, addresses, commit messages,
  logs and artifact bodies are excluded. Existing version 2 recordings remain readable.
- The time is the clock's, never an argument. An existing file is never replaced.
- A recording is refused if it was cut, joined, reordered or reformatted. **An edited value is not noticed**: it gives
  another report. Compare the digest.
- Do not commit recordings. They are metadata of real runs, and this repository holds synthetic data only.

## Investigate a receipt offline

```bash
PYTHONPATH=src:. python3 -m ci_collector.investigation receipt.json --expected-head COMMIT
```

Supply a sealed `ci_receipt.receipt` and an optional full expected head. The
command writes a sealed `ci_receipt.investigation` JSON record with the receipt
digest, repository, workflow, run and attempt IDs, head comparison, observation
state, artifact count and findings. Keep the receipt alongside the investigation
for replay. Replaying a receipt after a new observation requires that new receipt.

Cancellation, timeout and startup failure come from structured source
conclusions. Compilation, test, schema, dependency, resource and infrastructure
labels are phase hints based on exact step labels. They carry `STEP_LABEL` as
their basis. An unrecognized failing step is `UNCLASSIFIED`. Contradictory
collections report their metadata issues and omit failure classifications.
Findings carry numeric job and step IDs exclusively. The report's outcome is
`NO_DECISION` and independent acceptance is `NOT_OBTAINED`.

## Public runs of FZKML/model, 2026-12-25T21:59:21Z

20 of the 190 runs that existed then: all 9 failures, 4 of 20 cancelled runs and 7 successes, in two recordings.
Each run had one attempt. The collector was version 1.1.0. Version 1.2.0 records two more fields, so it refuses those
recordings, and its receipts have other digests.

| Event | Source conclusion | Runs | Collection | Outcome |
|---|---|---|---|---|
| Push | Failure | 5 | `COMPLETE` | `NO_DECISION` |
| Push | Cancelled | 2 | `COMPLETE` | `NO_DECISION` |
| Push | Success | 3 | `COMPLETE` | `NO_DECISION` |
| Pull request | Failure | 4 | `INCOMPLETE` | `NO_DECISION` |
| Pull request | Cancelled | 2 | `INCOMPLETE` | `NO_DECISION` |
| Pull request | Success | 3 | `INCOMPLETE` | `NO_DECISION` |
| Pull request | Success | 1 | `COMPLETE` | `NO_DECISION` |

| Recording | Report |
|---|---|
| `sha256:5d47940920e267cea8acddf45381f897c609f9d39e9505b13d115368ab09c668` | `sha256:f54d3b3c354eecdb3d20ed260864476c9ed38461b32ece930f839a7c23c049ca` |
| `sha256:98036b964dffc236b74a1888b7c89067426b82c5d766ed594056ee478422ea69` | `sha256:8b4102db78affdcf384c75e93366e643a3e98673c612a23477c88297333b9c47` |

Saved on Python 3.13 and replayed on 3.11 with the same digests. The recordings are not published, so another person can
repeat the procedure but not these digests.

**Nothing can be decided about these runs**, for three reasons. FZKML/model has no workflow contract, so its failed jobs count
as unexpected runs rather than as `FAIL`. Nobody took policy snapshots. GitHub drops the pull request from a run
once it is merged or closed, which leaves the collection incomplete.

## Limits

- Core and OS were not collected: this session had no API access to them.
- No retried run exists in this repository. Retries are covered by synthetic runs.
