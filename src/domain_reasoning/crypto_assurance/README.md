# Cryptographic engineering assurance (#259)

The offline API checks synthetic metadata for cryptographic operations and custody. It records scoped interoperability evidence for the unified model. The adapter ingests fixture receipts. The code defines no primitive, handles no real key material and starts no provider.

## Profiles and operations

A `crypto_assurance.profile` pins the algorithm ID, standard version, category, purpose, parameter rules, implementation library, release, revision, build and declared threat assumptions. The host supplies current trusted records, profile approvals, key heads, known answers and revocation state through `Desk`. An operation cites that exact profile and repeats its relevant pins. The operation must match the approved fixture policy and the categorical purpose of the primitive.

| Category | Rehearsed boundary |
|---|---|
| Symmetric encryption | Legacy AES-CTR reading requires separately verified authentication metadata. |
| Authenticated encryption | AES-GCM pins the selected key, nonce and tag sizes. Nonce uniqueness and associated-data binding are external assumptions. |
| Hashing | SHA-256 integrity requires a trusted expected digest. There is no key handle. |
| Signatures | Ed25519 and ML-DSA-65 distinguish signing and verification custody. Trust anchors and context binding are external assumptions. |
| KEM | ML-KEM-768 pins its fixture output sizes. Peer authentication is a separate protocol obligation. |
| KDF | HKDF-SHA-256 pins the fixture output length and names its key-source and derivation-context assumptions. |
| Commitments and zero-knowledge proofs | Separate fictional contracts pin a commitment context or verifier identity. They exercise classification and metadata checks only. |

These selected sizes and operations are fixture policies. Consult the current standard, approved provider and protocol owner before relying on an actual configuration. Profile evidence cannot establish nonce management, side-channel properties, security levels, or deployment eligibility.

## Custody and known answers

A key handle is a fixed-format opaque synthetic identifier. The record schemas have no key bytes, nonce, plaintext, ciphertext or secret-output fields. Key events are append-only and pin their immediate predecessor, role, profile, expiry and custody. A separate actor records the storage step before a generated handle becomes active. Rotation pins a separately active replacement explicitly linked to its predecessor and retires the old handle. Revoked, compromised, expired, destroyed, and stale handles cannot support a new operation. Destruction records a synthetic terminal state without certifying physical erasure. The host must authenticate event producers and current heads and establish actual separation of duties before any application. [NIST SP 800-57 Part 1 Rev. 5](https://csrc.nist.gov/pubs/sp/800/57/pt1/r5/final)

A recorded vector receipt binds the approved implementation, profile, action, vector ID, public input digest, expected result and observed result. The host's independently supplied fixture catalogue pins the source, public input digest and expected result, while the result record names a distinct producer. Missing, stale or out-of-scope evidence yields an explicit unknown. An exact mismatch fails. A matching named fixture retains `NO_DECISION` and grants no authority. The SHA-256 `abc` expected digest is public reference data. The other expected and observed values are synthetic receipt fields. [RFC 6234](https://www.rfc-editor.org/rfc/rfc6234)

The existing Core public capability inventory is read-only reference context. The fixture-provider identity makes no claim about Core's registry or compatibility. A later approved adapter must resolve its separately admitted pinned library, consume authorized public vectors in an approved test environment and supply scoped receipts. [FZKML Core capability inventory](https://github.com/FZKML/fzkml/blob/be58dabcccb14a24127929b767bc0741550e29b1/experiments/m0/scoped-capabilities-v1.json)

## Typed statements and migration

`reasoning_inputs` emits a `claim.graph` and an existing `domain_reasoning.proposal` for exactly one named conformance observation. The host can supply them through S08's quote-pinned `RecipeBinding`. Supply a live `Desk` callback so the original observation is reassessed when current inputs or custody change. The adapter supports the named conformance claim, while stronger security claims stay unsupported in the existing recipe. Withheld metadata does not become an offer. Gateway quote permissions remain with #233.

The migration record compares exact, currently admitted profiles of the same category and purpose. An Ed25519-to-ML-DSA-65 signature transition becomes a research candidate for review. A signature-to-KEM substitution is incomparable. Existing clients, protocol negotiation, key inventories, storage formats, approved test vectors, change windows and rollback all require evidence before an owner can authorize deployment. Research status grants no activation. [FIPS 203](https://csrc.nist.gov/pubs/fips/203/final) · [FIPS 204](https://csrc.nist.gov/pubs/fips/204/final) · [NIST SP 800-227](https://csrc.nist.gov/pubs/sp/800/227/final)

## Reproduce

```sh
PYTHONPATH=src python3 -m domain_reasoning.crypto_assurance.synthetic
PYTHONPATH=src python3 -m domain_reasoning.crypto_assurance.synthetic --measure
python3 tools/run_tests.py test_crypto_assurance test_domain_reasoning test_conformance test_claim_graph
python3 tools/check.py
```

The matrix has 63 policy and known-answer cases across nine profiles. It reports accepted synthetic observations, explicit unknowns and denied cases. Regression tests also exercise revoked and compromised custody, stale heads, wrong key roles, rotation, destruction and the typed-statement handoff. The timings describe only the offline record checks. Runtime provider conformance, real key management, security analysis and independent acceptance remain unassessed.
