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
   A change to existing tests also needs a run of the old tests on the new code.
7. `Repairs.close` deletes the copy and returns the cleanup receipt. `Repairs.abandon` also ends the lease and
   withdraws the proposal, so that nobody can approve it and someone else can take the paths.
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
diff. The general list is in [`protected.py`](protected.py). The model repository also protects
`src/task_pipeline/`, which connects authorization, parser, worker and patch checks.
`Repairs(protected=…)` can add repository-specific paths.

## Changed tests

New tests are free. If a change touches a test that existed before, two things are checked:

- **Text.** Every line that was changed, removed, moved, shadowed or switched off is a finding, by file. This
  reads lines and never runs or parses the code. It is careful on purpose: renaming a variable is a finding too.
- **The old tests on the new code.** `Repairs.old_tests_tree` names the tree with the new code and the tests as
  they were. Pass its run as `original`. It shows what the new tests may hide.

| Reason for `REJECTED` | Cause |
|---|---|
| `old_tests_not_run` | An existing test changed, and `original` is missing |
| `tests_weakened` | There is a finding, or an old test fails on the new code, and nobody reviewed it |

If the change is right, for example because the old test was wrong, an independent review for
`edit_protected_path` on this exact diff allows it. The findings stay in the record.

## Plans

`make_plan` records what an agent with a read-only lease intends: a repair, feature, refactoring, documentation or
dependency update. It permits nothing. The kind decides what must be shown, and a plan that does not fit its
kind is refused, such as a feature without a test or a refactoring that touches tests. `needs` lists the reviews
that will be required. Pass the plan to `submit`, and any other change is refused as `outside_plan` or
`plan_incomplete`.

## What each kind must show

The plan decides the kind. Without a plan it is a repair, so work cannot skip its tests by not having one.

| Kind | `before` runs on | `after` must show | Also |
|---|---|---|---|
| `repair` | The old tree. The named tests fail | They pass, and nothing else breaks | |
| `feature` | `Repairs.new_tests_tree`: old code, new tests. The new tests fail | They pass, and nothing else breaks | A test that already passes on the old code shows nothing |
| `refactor` | The old tree | Exactly the same tests with the same outcomes | No test and no dependency file may change |
| `dependency_update` | The old tree | Nothing breaks | An independent review |
| `documentation` | No run | No run | Only text files outside tests and dependencies |

**Any** change to a dependency file, also inside a repair, needs an independent review for `edit_protected_path` on
this exact diff. Tests cannot say where a package comes from or what its licence allows.

## Pull request text

`pull_request` writes a title and a body from a proposal that was shown to work. It opens nothing. Text from the
record is shown as code, so it cannot close issues, mention people or add headings.

## When evidence counts

Both runs must use the same fixture, toolchain, environment and command. The first must be on the base
tree, or for a feature on the old code with the new tests, the second on the proposed tree. Otherwise the attempt is `REJECTED`:

| Reason | Cause |
|---|---|
| `evidence_for_another_tree` | For example a green run that has nothing to do with this patch |
| `evidence_not_comparable` | A different fixture, toolchain, environment or command |
| `failure_not_reproduced` | The named tests did not fail before |
| `failure_remains` | They do not pass afterwards. Skipped is not passed |
| `test_removed`, `regression` | A test disappeared, or one that passed no longer does |
| `behaviour_changed` | A refactoring changed the outcome of a test, or added one |
| `nothing_tested` | No test passed before, so nothing can show that nothing broke |
| `dependency_not_reviewed` | A dependency file changed, and nobody independent reviewed it |

`evidence.boundary` says how isolated the runs were. **`mock` means nothing was executed.** All evidence
in this repository is `mock`.

A `PROPOSED` record still carries `NO_DECISION`. Every attempt stays in the history as a revision, with
its limitations, its risks and its rollback steps. Changed files without a test, and changed dependency
files, are added to the risks automatically.

A revoked decision, run, worker image, evidence record or policy review refuses the proposal, and later its
approval. So does a withdrawn lease.

## Limits

- `tests/` of this repository is not protected, because most repairs must add tests. A new test that checks
  nothing is noticed only for a feature, and only if it passes on the old code.
- A refactoring is as well shown as its tests are good. Files without a test are listed as a risk.
- A feature that extends an existing test file needs a review if its other new tests already pass on the old code.
- `documentation` goes by the name of a file. Some project could run a text file.
- The text check can be fooled, for example by a new helper that replaces an old one, a settings file that deselects
  tests, or `if (x) {` around an assertion in a language without meaningful indentation. The old tests on the
  new code catch most of this, but only as far as those tests go.
- The source must be a local copy that agents cannot write to. Its settings are checked, not confined.
- The person or worker editing the files must be stopped before `capture`. Changes made during it are not
  detected.
- The worker states which tree it tested. Until a reviewed worker image derives that from its input,
  a dishonest worker could lie about it.
- The test map is supplied by the caller. The symbol index (#13) can produce one, but is not wired in.
- New executable files cannot be proposed.
- Tested with git 2.43 only.
