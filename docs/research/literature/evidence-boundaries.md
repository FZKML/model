# Core evidence map

These reference locations are pinned to Core commit
`b64c88c02c87825f135845eba4f02c90ddfab3b2`. The identifiers below are Git blobs
observed at that commit. They locate source material for later review. The
Model benchmarks and adapters in this work use synthetic evidence.

| Area | Pinned Core reference |
| --- | --- |
| Arithmetic representation and numerical contract | `specs/NUMERIC-CONTRACT.md` · `d4093e7a765c7478dcfd48d11bdc4d5b396247f2` |
| Machine-readable numerical parameters | `specs/numeric-contract-v1.json` · `461c1aa5580b00323ed1ade893d718ecdc59ed5f` |
| Proof and constraint code | `crates/fzkml-core/src/proof.rs` · `e5420c4a9940d57b9fa4ed6aaadef25eec991aca` |
| Contribution and model input boundary | `specs/contribution-envelope-v1.json` · `f12574ae58f8955bf67a2b19087eb74a144e89ba` |
| Protocol and commitment declarations | `specifications/protocol-v1.json` · `326889404a83fb43c2f2ffa3148ffcf72c45ca04` |
| Verification artifacts | `specs/vectors/receipts-v2/manifest.json` · `9e46d40442d796cf7229fb8ba37e14aa83d1bd7a` |

The proof source names `public_inputs` and `verify` entry points. The pinned
contract and manifest record the associated reference boundary. [Core at the referenced revision](https://github.com/FZKML/fzkml/tree/b64c88c02c87825f135845eba4f02c90ddfab3b2)

## What Model records establish

| Record | Evidence boundary |
| --- | --- |
| `literature.catalogue` and `literature.transfer` | Exact editions, result locations, attributed assumptions, and recorded independent replication or refutation. A technical specification supplies a declared contract. |
| `conformance.suite`, `conformance.run`, and `conformance.report` | Agreement on named arithmetic, encoding and receipt cases. The report retains the suite and run identities and distinguishes recorded verifier outcomes from independent review. |
| `formal.statement`, `formal.receipt`, and `formal.conclusion` | A statement and result under a named checker, domain, assumptions and artifact digests. The S13 receipts are mocks for benign finite properties. |
| `formal.portfolio` | Coverage by statement, rule and file, with negative results and unresolved correspondence kept visible. |

A model computation commitment can be treated as an input identity only when
the applicable source contract, build, and artifact are pinned. The evidence
here supports recorded conformance and source correspondence only within their
stated scope. Cryptographic assumptions remain attributed to their exact source
and edition. Broader security and implementation conclusions require separate
evidence and independent review.

## Pinned result lookup

`find_results(record, field, versions=…)` verifies a catalogue record and selects
an exact field from the caller's allowed edition IDs. The caller must be allowed
to use the catalogue metadata. The response carries the catalogue digest, exact
edition and result IDs, artifact digest and locator. Missing pins, withdrawals
and disputes remain visible in `standing`. The source's reported nature and
study status are metadata. Use `reading` with a current rights decision to open
artifact bytes.

Catalogue version 1.3 also gives multiparty computation, commitments, and
general machine learning their own fields. A transfer keeps the exact field
from the selected result.
