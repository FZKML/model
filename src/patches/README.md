# Patch proposals and repair history (#23)

Answers: **what exactly would change, who was allowed to propose it, and what shows that it repairs the
failure?** The result is a proposal record and its diff. Nothing here pushes, merges or changes a source
repository, and nothing here runs code from one.

## From failure to proposal

1. An agent holds a live write lease (#20) on the current commit.
2. `Repairs.open` copies that one commit into a disposable directory. The editor gets only `files/`.
   Git's own data sits beside it, out of reach, and history is not copied.
3. The editor is stopped, then `Repairs.capture` computes the exact change and its digest.
4. The agent asks the broker for `propose_patch` on exactly these paths and this digest.
5. Workers (#21) run the same tests on the old tree and on the new one.
6. `Repairs.submit` checks all of it and records the attempt as `PROPOSED` or `REJECTED`.
7. `Repairs.close` deletes the copy and returns the cleanup receipt.
8. Someone independent runs `replay` with the source, the proposal and the diff, and reviews it.
   `Repairs.approved` accepts their review only for the current attempt, its exact digest and an
   unmoved base.

## Refused changes

| Code | Cause |
|---|---|
| `dirty_base` | The source has uncommitted changes, or the copy is not the commit |
| `unsafe_configuration` | The source repository's settings could start a program |
| `stale_base` | The repository moved on |
| `path_escape` | Outside the lease, a name that is not in normal form, or a new name that differs from another only in case or Unicode form |
| `link_escape` | A symbolic or hard link, or a submodule |
| `implicit_change` | Something the diff would not show: an ignored file, a nested repository, a pipe, or paths other than those the broker allowed |
| `mode_change` | A file becomes executable or stops being so |
| `protected_path` | A path that controls checks, ownership or agents, without its own review |
| `lease_ended`, `lease_expired` | A stale writer |

Editing a protected path needs an independent `trust.review` for `edit_protected_path` on this exact
diff. The general list is in [`protected.py`](protected.py). `Repairs(protected=…)` adds paths for a
repository, and nothing removes one.

## When evidence counts

Both runs must use the same fixture, toolchain, environment and command. The first must be on the base
tree, the second on the proposed tree. Otherwise the attempt is `REJECTED`:

| Reason | Cause |
|---|---|
| `evidence_for_another_tree` | For example a green run that has nothing to do with this patch |
| `evidence_not_comparable` | A different fixture, toolchain, environment or command |
| `failure_not_reproduced` | The named tests did not fail before |
| `failure_remains` | They do not pass afterwards. Skipped is not passed |
| `test_removed`, `regression` | A test disappeared, or one that passed no longer does |

`evidence.boundary` says how isolated the runs were. **`mock` means nothing was executed.** All evidence
in this repository is `mock`.

A `PROPOSED` record still carries `NO_DECISION`. Every attempt stays in the history as a revision, with
its limitations, its risks and its rollback steps. Changed files without a test, and changed dependency
files, are added to the risks automatically.

A revoked decision, run, worker image, evidence record or policy review refuses the proposal, and later its
approval. So does a withdrawn lease.

## Limits

- `tests/` of this repository is not protected, because most repairs must add tests. A removed or newly failing
  test rejects the attempt, but a test that was made weaker does not: the reviewer must look.
- The source must be a local copy that agents cannot write to. Its settings are checked, not confined.
- The person or worker editing the files must be stopped before `capture`. Changes made during it are not
  detected.
- The worker states which tree it tested. Until a reviewed worker image derives that from its input,
  a dishonest worker could lie about it.
- The test map is supplied by the caller. The symbol index (#13) can produce one, but is not wired in.
- New executable files cannot be proposed.
- Tested with git 2.43 only.
