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

Both Git readers check that `SHA256SUMS` lists every imported file exactly once
and that each digest matches the pinned Core bytes and the OS copy. They bind the
`PIN` bytes in the graph and refuse a declared repository other than Core.
Candidate comparisons retain the original OS manifest as historical input.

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

## One artifact, everything it stands on

`trace(graph, artifact)` seals one record with the OS revision, every Core revision, the specifications,
fixtures, feature lock, toolchain, build target, configuration and verification scope, each with its
digest. What the graph does not name is listed in `missing`.

- `standing` is `RELEASED` only through the artifact's own bound release. Merged code is `DEVELOPMENT`.
- `unreleased_inputs` names the inputs that no release covers, also under a released artifact.
- `outdated(trace, graph)` says why a trace is no longer current: `specification_changed`,
  `fixture_changed`, `dependency_changed`, `configuration_changed`, `toolchain_changed`,
  `build_target_changed`, `verification_scope_changed`, `revision_changed`, `release_changed`.
  Evidence for a trace counts only while the list is empty. A bound release is part of the closure
  even when the graph writer recorded it only as a node property. A change to that release invalidates
  evidence about the artifact and its consumers.

### On the real repositories

`revision.py` reads two artifacts from Git objects: the kernel source and the imported Core vectors.

```bash
PYTHONPATH=src python3 -m traceability.revision ../fzkml ../fzkml-os \
  43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37 d08dab5e2708404483e1245f33223eed7237a7ba \
  44a322f956139b5df3884e0f11c539305d2ccea2 d08dab5e2708404483e1245f33223eed7237a7ba
```

The arguments are the two checkouts, the newest known commit of each main branch, and the two OS commits
to compare.

| | Kernel source | Imported Core vectors (`pilot-a1`) |
|---|---|---|
| Standing | `DEVELOPMENT` | `DEVELOPMENT` |
| Core revision consumed | **None** | `780e723eda17f0198998748f124d0825c4a1d0cd` |
| Not named | Core revision, fixture, specification | Build target |
| Outdated at the second commit | `artifact_changed`, `verification_scope_changed`, `revision_changed` | `revision_changed` |
| Files with other bytes | The source, `os-kernel.sh`, `os-qemu.sh` | None |
| Trace | `sha256:6f8497d74294304fc7de049b960a782b2d969d53b424bcda0aa92e70ac6e2586` | `sha256:11270e6b428dc4b8fc622a85856b2160cdf9b2d82ff0f443d8135859fab7463e` |

Impact of the move: `sha256:04ab538fb9e791388df0a125c74e6ea46bc13899c289d5112400000ca0d8920b`.

So a result about the Core vectors says nothing about the OS kernel yet: the kernel uses nothing from Core.
The vectors are checked on a host with Core's own toolchain, and no file states for which target.

## Replay the tests

```bash
python3 tools/run_tests.py test_release_link
```

## Limits

- **Neither product has a tag or release**, so release status is unknown and no released graph exists.
- The graph holds what the caller puts in. It cannot find a dependency nobody declared.
- The real queries cover the kernel source and one pinned import. Images, SBOMs, attestations and
  reviews are covered by synthetic graphs only. A source is not an image: no build was run.
- `revision.py` lists by hand which files are configuration and which define a check. A new file that
  nobody adds to the list is not noticed.
- Reaching main is what makes a commit `MERGED`. Git tags are not read as releases.
- Repository ids are not in Git objects. Both were read from GitHub's metadata once and are constants.
