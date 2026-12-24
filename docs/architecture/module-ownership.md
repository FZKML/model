# Module ownership

One issue writes each path. Everyone may read. To change a path you do not own, ask on the owning
issue. Paths come from the issue text; this table proposes them and assigns no people.

| Issue | Code and documents | Schemas (`schemas/…`) |
|---|---|---|
| #1 | `docs/programme/` | |
| #2 | root files, `.github/`, `tools/`, `src/fzkml_common/`, `docs/adr/`, `docs/architecture/`, `docs/contracts/`, `docs/evidence/` | `common` |
| #3 | `src/recovery/`, `docs/recovery/history/` | `recovery` |
| #4 | `src/register/`, `docs/recovery/register/` | `register` |
| #5 | `src/trust_boundary/`, `docs/security/` | `incidents`, `trust` |
| #6 | `src/reviewer/`, `docs/review/` | `reviewer` |
| #7 | `src/archive/`, `docs/recovery/catalogue/` | `archive` |
| #8 | `src/source_identity/` | `source` |
| #9 | `src/policy/` | `rights` |
| #10 | `src/intake/` | `acquisition` |
| #11 | `src/model_manifest/` | `model` |
| #12 | `src/parsing/` | `parser` |
| #13 | `src/repo_index/` | `symbol` |
| #14 | `src/spec_graph/` | `spec_graph` |
| #15 | `src/literature/`, `docs/research/literature/` | `literature` |
| #16 | `src/claim_graph/` | `claim` |
| #17 | `src/retrieval/` | `context` |
| #18 | `src/memory/` | `admission` |
| #19 | `src/gateway/` | `inference` |
| #20 | `src/broker/` | `task` |
| #21 | `specs/worker/` | `worker` |
| #22 | `docs/infra/isolation/` | |
| #23 | `src/patches/` | `repair` |
| #24 | `src/verifier/` | `verdict` |
| #25 | `adapters/core/`, `adapters/os/` | `ci_event` |
| #26 | `src/ci_collector/` | `ci_receipt` |
| #27 | `tests/ci_controls/`, `docs/verification/ci/` | `verdict/control_matrix` only |
| #28 | `src/privacy/` | `observer` |
| #29 | `benchmarks/conformance/` | `conformance` |
| #30 | `adapters/formal/` | `formal` |
| #31 | `src/reproduction/` | `environment` |
| #32 | `src/experiments/` | `experiment` |
| #33 | `src/os_assurance/unsafe_review/` | `unsafe` |
| #34 | `src/os_assurance/boot/` | `machine` |
| #35 | `src/os_assurance/isolation/` | `isolation` |
| #36 | `src/os_assurance/conformance/` | `native` |
| #37 | `src/eval_isolation/`, `specs/evaluation/isolation/` | `eval_request` |
| #38 | `src/scorecard/`, `benchmarks/protocol/` | `scorecard` |
| #39 | `src/routing/`, `benchmarks/routing/`, `docs/models/` | `routing` |
| #40 | `src/observability/` | `metrics` |
| #41 | `src/traceability/` | `release_link` |
| #42 | `src/remote_evidence/`, `docs/infra/remote-evidence/` | `sync` |
| #43 | `src/readiness/`, `docs/qualification/` | `readiness` |

**One change from the issue text:** #33–#36 propose `src/os/`. `src/` is on the import path, and a
package named `os` there clashes with Python's standard library, so this table uses
`src/os_assurance/`.

## Adding a module

1. Put schemas at `schemas/<module>/<name>-<version>.json`, closed with
   `"additionalProperties": false`, and with `$id`
   `https://github.com/FZKML/model/schemas/<module>/<name>-<version>.json`.
   Use the shared definitions through `../common/defs-1.0.0.json#/$defs/…`.
2. Put code in `src/<module>/`, tests in `tests/test_<module>.py`, and fixture generators in
   `tests/gen/<module>.py`. All are found automatically.
3. Depend only on `fzkml_common` and on modules your issue lists as predecessors.
