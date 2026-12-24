# 0001 · Boundaries, language and storage

**Status** Proposed (#2). Needs owner acceptance.

## Context

Six sessions work in parallel on an empty repository. They need one stable interface before any
integration, and a way to keep untrusted content away from decisions.

## Decision

1. **Product authority stays put.** Core owns specifications, portable references and hosted runs.
   OS consumes pinned Core inputs. This repository reads both and changes neither.
2. **Five planes.** Acquisition, isolated processing, retrieval and memory, agent execution, and
   governance and evidence. Only governance decides. Details are in #5.
3. **Contracts are JSON Schema 2020-12 files plus byte-level rules.** Python is one implementation.
   A Rust component can replace any module by meeting the same schemas and fixtures.
4. **Python 3.11+ and SQLite for orchestration and metadata.** Both are installed, need no service,
   and give transactions and offline operation. The one direct dependency set is `jsonschema` with
   its `referencing` resolver, at the versions Core already pins.
5. **One package per module under `src/`**, with its schemas under `schemas/<module>/`. No shared
   registry file exists, so parallel sessions do not conflict.

## Alternatives

| Option | Why not now |
|---|---|
| Rust throughout | Better for hostile input and speed. Slower to iterate while contracts still move. Parsers that touch hostile bytes stay behind a process boundary (#12) in any language. |
| PostgreSQL or a queue service | Adds operations and credentials before any concurrent load exists. |
| A hand-written validator | No dependency, but we would own a second reading of JSON Schema. |
| Protobuf or CBOR | Compact, but harder to review in a pull request. |

## Consequences

SQLite allows one writer at a time and suits one host. Digests rely on canonical JSON, so the byte
rules are frozen with envelope 1.x. Python is not an isolation boundary: untrusted parsing and
execution need separate workers.

**Reconsider if** more than one host must write, record volume makes single-writer latency a measured
problem, or a decision path must run where Python cannot.
