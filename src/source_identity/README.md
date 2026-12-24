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

## Limits

- A repository that really changes owner is blocked too, until that route exists.
- A blocked identity has no unblock route yet. A governance decision record is needed for that.
- One false conflict report can block an object. That is the safe direction, but observers must be
  authenticated (#5) before their reports are accepted.
- Extracting archives is #12. This module only judges the listing.
- Keep these records in `GovernanceStore.records` (#5). In a ledger that can be restored, an old backup
  would forget a conflict.
- Two hosts that serve one repository, such as a mirror, are two repositories here.
- Lookups scan the ledger. Add an index before large catalogues.
