# Releases and dependencies (#41)

A graph of exactly what an OS artifact consumed, and what a change makes out of date. Schemas:
`schemas/release_link/`. Edges point from the consumer to what it depends on.

| Rule | Code |
|---|---|
| Core never depends on OS, not even through a relabelled repository | `reverse_dependency`, `wrong_side` |
| Only full commit ids. No tag, branch or short id | `moving_reference` |
| `RELEASED` needs a release of the same repository and commit | `release_unbound` |
| Unmerged or unknown code cannot name a release | `unmerged_as_released` |
| A released artifact cannot rest on a candidate or unknown input, at any depth | `unreleased_dependency` |
| The features requested are the features built | `feature_drift` |
| No cycle, duplicate or unknown end | `dependency_cycle`, `duplicate_edge`, `unknown_node` |

What is not known stays in the record: `no_release_known`, `status_unknown`, `repository_id_unknown`.

## When something changes

`impact(before, after)` follows every edge back from the changed nodes, in both graphs. Everything it
reaches is no longer current. Reviews, attestations and claims move to `historical`, never deleted, and
`requalify` lists what to repeat and because of which change. A new commit with the same bytes also
counts, because a review names a commit.

## The OS pin, on real revisions

The OS imports 16 Core files at a pinned commit (`fixtures/pilot-a1/PIN`). What if the pin moved to Core
main?

```bash
PYTHONPATH=src python3 -m traceability ../fzkml ../fzkml-os \
  44a322f956139b5df3884e0f11c539305d2ccea2 fixtures/pilot-a1 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

| Result | Value |
|---|---|
| Pinned commit | `780e723eda17f0198998748f124d0825c4a1d0cd`, on Core main |
| Imported bytes equal Core's at the pin | 16 of 16 |
| Bytes that differ on Core main | 2: `specs/contribution-envelope-v1.json`, `specs/rejection-codes-v1.json` |
| No longer current after a move | `os:pilot-a1` and everything that relies on it |
| Impact digest | `sha256:d600abc82aad9afc42ea9c258bff381659771c911f0ba7ef0357f7498e8275ac` |

Nobody has moved the pin. The second graph is marked `CANDIDATE`.

## Replay the tests

```bash
python3 tools/run_tests.py test_release_link
```

## Limits

- **Neither product has a tag or release**, so release status is unknown and no released graph exists.
- The graph holds what the caller puts in. It cannot find a dependency nobody declared.
- The real query covers one pinned import. Feature locks, images and SBOMs are covered by synthetic
  graphs only.
- Repository ids are not in Git objects. Both were read from GitHub's metadata once and are constants.
