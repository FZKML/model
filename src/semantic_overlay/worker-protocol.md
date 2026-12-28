# Design: metadata from a real compiler (not built, not approved)

A Rust build runs code: build scripts, procedural macros, and whatever they start. So compiling untrusted
source is running untrusted source. Until everything below exists, `origin` stays `synthetic`.

## Conditions before the first real run

1. The isolation of #22 is independently accepted. A container alone is not enough.
2. The owner of the repository and #9 permit building that source and keeping the metadata.
3. #21 has a worker profile for this one job, and #20 issues a lease for each run.
4. A new schema version admits another `origin` and names the worker run. Version 1.0.0 never will.

## One run

| Step | Who | Rule |
|---|---|---|
| Ask | Requester, through #20 | Names commit, lock file, toolchain digest, target and features. No free arguments |
| Fetch | Trusted side | Source and dependencies by digest, before the worker starts |
| Build | Worker | No network, no credentials, read-only input, limits on time, memory, disk and processes |
| Emit | Worker | Raw tool output into a fixed place. It is untrusted |
| Reduce | A second, separate process | Reads raw output with fixed limits. Keeps names, kinds, places and digests. Drops messages, documentation, paths outside the tree and environment values |
| Seal | Trusted side | Checks the build identity against the request, not against what the worker says |
| Delete | Trusted side | Raw output and the build directory, by a set time |

## What stays untrue even then

- Hostile source can make the compiler report false names, because a macro decides what it expands to.
  Metadata from an untrusted crate describes that crate only. The join enforces this per package.
- Items without a place cannot be cited, and are refused.
- `cargo metadata` and rustdoc's JSON change their format. The reducer accepts named versions only.
- Rustdoc lists no uses. They need the compiler's own analysis, which has no stable format.

## Open questions

- Which toolchains, and who approves their digests?
- Are procedural macros run at all, or are crates that need them refused at first?
- Is an expanded-code digest enough to detect a changed macro, or must the macro crate be pinned too?
