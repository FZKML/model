# Source identity (#8)

Answers one question: **which exact object is this, and when and where was it seen?** It says nothing
about whether anyone may use it. That is #9.

| Record | Means | Id built from |
|---|---|---|
| `source.identity` | One object under one owner | type, ecosystem, owner, locator, revision, artifact digest |
| `source.occurrence` | One observation of it | identity, origin, requested name, time, purpose, observer |

An occurrence names owner, origin, revision, artifact digest and observed time in its payload, and
purpose in its envelope.

## Object types

| Type | Locator | `revision` |
|---|---|---|
| `repository` | host and permanent numeric id | `id:<number>` for that same number; has no bytes, so it never stands for content |
| `git_commit`, `git_tree`, `git_blob` | repository, object format | Git object id, recomputed from the content |
| `package_version` | name, file name | version |
| `document_revision` | provider, document id, native or export, media type | provider revision |
| `archive_member` | container identity, path | container digest |
| `acquired_artifact` | name, class (toolchain, model, dataset, paper, other) | publisher revision |

For a Git object, `artifact.digest` is the SHA-256 of its content, separate from its Git id.

## Rules

- **Digests are computed from bytes**, not accepted from a report, when an identity is built. The one
  exception is `expect_identity`, which names an artifact before it is acquired, from its published
  digest. #10 checks the bytes against it.
- **A name is never an identity.** `require` takes an identity id only. File names, URLs, tags and
  floating revisions such as `latest` are refused.
- **Same bytes, two owners: two identities.** `duplicates` lists them side by side, so each keeps its
  own rights.
- **Nothing is merged or overwritten.** What an observation shows is recorded as its status:

| Status | Meaning | Effect |
|---|---|---|
| `consistent` | Agrees with everything known | None |
| `moved_ref` | A tag or other name now points elsewhere | Both objects stay valid |
| `changed_bytes` | One published revision has two contents | Both are blocked |
| `conflicting_metadata` | One identity was reported with different facts, or one repository under two owners | All of them are blocked |

- **Parents come first.** A member needs its known container, and a Git object its repository, under the same owner. A blocked
  parent blocks everything below it, whenever the conflict was reported.
- **Paths are refused, not repaired**, if two tools could read them differently: absolute, `..`, `\`,
  `:`, control or invisible characters, non-NFC text, reserved device names, trailing dots or spaces.
  `check_members` also refuses duplicates, case collisions and a file used as a directory.

## Unblocking a source

A conflict ends only through a `source.resolution`: a signed finding by a `source_reviewer` in the
governance plane. `Resolutions(store, authority).record(statement, now, content)` checks it.

| Rule | Refused with |
|---|---|
| It names the identity that is right, all others, and every conflicting report | `conflict_changed` |
| The bytes at hand match the selected identity | `artifact_mismatch` |
| Its evidence is a new sighting of that identity, after every other report and at most 7 days old | `evidence_not_fresh` |
| No evidence counts twice, also after a withdrawal | `evidence_already_used` |
| The observer is enrolled and not revoked | `unknown_principal`, `revoked` |
| The reviewer never shared a controller with the observer or anyone enrolled who reported the conflict | `reviewer_not_independent` |

What follows from it:

- **Only the selected identity works again.** The others stay blocked, with everything below them.
- **Any further conflicting report blocks it again**, also a repeat of the losing side. A new revision that covers
  that report, with new evidence, supersedes the old one.
- **It can be taken back.** A `withdrawn` revision blocks the source at once and needs no evidence. Revoking the
  reviewer or the resolution does the same.
- **It brings no permission back.** A permit for this object, or anything inside it, counts only if it was granted
  after the resolution was recorded, and is also dated after it. Withdrawals and prohibitions stay in force.
- A repository that changed owner is settled the same way. Objects under the old owner stay blocked, and the new
  owner's need their own identities and grants.
- A `Registry` built without the governance store cannot see revocations, so it honours no resolution.

## Limits

- The time of an observation is what the observer claims. The order of reports is not: it is the order of the ledger.
- One false conflict report can block an object. That is the safe direction, but observers must be
  authenticated (#5) before their reports are accepted. If the first report of an object gave a wrong size for the
  right digest, the block cannot be lifted yet: the size is part of the stored identity.
- Extracting archives is #12. This module only judges the listing.
- Keep these records in `GovernanceStore.records` (#5). In a ledger that can be restored, an old backup
  would forget a conflict.
- Two hosts that serve one repository, such as a mirror, are two repositories here.
- Lookups scan the ledger. Add an index before large catalogues.

## Derived evidence

`record_derivation` records a digest for the exact output bytes and links one
output occurrence and up to 64 distinct material occurrences. It pins the
transform's code and configuration digests. Both observations of the same bytes
remain distinct, even when they resolve to the same identity. An archive member
must use its container's owner.

Use the governance ledger. `verify_derivation` reopens the exact stored receipt
and its referenced occurrences. A later source conflict or a withdrawn source,
parent, or occurrence makes it unusable. The receipt contains digests and opaque
references. It records provenance without granting rights, validating an argument,
or attesting that a transform ran. A reviewer can replay the pinned transform
where the material is authorized.

A derivation can declare `research_domain` as `cryptography`, `zero_knowledge`,
`federated_learning`, `distributed_protocols` or `native_systems`. This selects
the 1.1.0 receipt, incorporates the domain into its exact subject identity and
preserves `NO_DECISION`. Calls that omit the declaration still produce and
verify the original 1.0.0 receipt with its original subject identity. The
research domain is producer-supplied classification. Technical verification
and live access decisions require their own evidence.

Derivation version 1.2 adds declared mathematics, privacy, secure aggregation
and machine-learning domains. Existing inputs still produce their original
record versions. When using a receipt, check the exact repository, container
and within-revision references of each occurrence against the registry.
The domain is descriptive metadata. Verify source-use rights separately.
