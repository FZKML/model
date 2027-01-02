# Programme status (#147)

Answers, for one exact commit of `main`: what is really on it, what is only said to be, who has to act next.
The current answer is in [`docs/programme/status.md`](../../docs/programme/status.md).

**It reads and reports. It cannot accept, close, assign, post or qualify anything.**

## Take a new snapshot

Needs a full clone, `gh`, `jq`, and the results of #27 for the last two files. Fetches and the export use the network to read GitHub. All capture, verification and object inventory work is offline.
PR heads can omit historical merges from deleted staging branches. After the export, inspect which exact objects the clone lacks.

```bash
git fetch origin main '+refs/pull/*/head:refs/remotes/pull/*'
```

```bash
bash src/programme_status/export.sh fzkml/model "$(git rev-parse origin/main)" /tmp/export
```

```bash
PYTHONPATH=src python3 -m programme_status missing-objects --exports /tmp/export --base "$(git rev-parse origin/main)"
```

Each missing object lists the base or PR roles that need it and the exact `git fetch` arguments. For example, the
off-main merge of #123 can be fetched by content ID:

```bash
git fetch --no-tags origin 7408e004f8ad568416ed69bb175c8d8f2f4882b7:refs/audit/programme/7408e004f8ad568416ed69bb175c8d8f2f4882b7
```

These fetches update local audit refs only. Rerun the inventory before capture. When the server cannot provide an
object, capture still records missing evidence. A replacement needs the exact historical merge and a matching
patch proof. Open PR merge previews are outside the object inventory.

```bash
PYTHONPATH=src python3 -m programme_status capture --exports /tmp/export --base "$(git rev-parse origin/main)" --at "$(date -u +%FT%TZ)" --controls docs/verification/ci/matrix-93f0d20.json docs/verification/ci/evidence-93f0d20.json
```

This adds `snapshot-<commit>.json` and `report-<commit>.json` in `docs/programme/status/` and writes `status.md` again. An existing
snapshot is never replaced. After a change to `plan.json`, a new snapshot is needed: a snapshot names the plan it was made with.
A second one for the same commit gets the name `snapshot-<commit>-2.json`. It must be newer, and the status always shows the newest.

To check what is committed, and whether it is about the newest `main`:

```bash
PYTHONPATH=src python3 -m programme_status --check --base "$(git rev-parse origin/main)"
```

To also find what time alone has made wrong, say what time it is. A snapshot older than seven days (`--max-age`) and an
acceptance that has expired since are then reported:

```bash
PYTHONPATH=src python3 -m programme_status --check --now "$(date -u +%FT%TZ)"
```

The check repeats every proof about the history from the clone. It ends with 0 if all is well, 1 if something is stale or inconsistent, and 2 if the input is refused.

## Where each fact comes from

| Fact | Source |
|---|---|
| Merged, open, closed, checks | GitHub, as exported. Titles, bodies and names are dropped before anything is written, and extra fields are refused |
| On `main` | The history in the clone. A merged flag alone never counts |
| Replaced | `replacements` in `plan.json`, **and** the same changes in the later pull request, compared by `git patch-id --verbatim` (Git 2.39 or newer), so spacing counts: commit by commit, or as one squashed change |
| Titles, blockers, next steps | People, in `plan.json`. It is not evidence. Addresses, keys and links outside this repository are refused |
| Controls | The two matrices of #27. What only the switched-off code passed is listed apart and does not count |
| Level | `readiness.status` records of #43, if there are any |

For the `b1d0323` capture, supply `docs/verification/ci/matrix-e9d0771.json` and
`docs/verification/ci/evidence-e9d0771.json`. The report records whether that collector evidence is current at the chosen base.

## What must not be taken for something else

An issue can be in several of these. Only the last one is a qualification.

| Class | An issue is in it if |
|---|---|
| `open_work` | Nothing is on `main`, a pull request is open, or the plan says that engineering has more to do |
| `merged` | At least one of its pull requests is on `main`, or was replaced by one that is |
| `partial` | Some linked work is missing from `main`, or the plan says `partial` |
| `superseded` | (Pull requests.) Replaced by a later one with the same changes |
| `synthetic_tests_passed` | It has work on `main` and the checks pass there. **All of these tests use invented data** |
| `acceptance_evidence_missing` | The plan names something that has to be observed in reality first |
| `acceptance_claimed` | Someone outside this tool says that an independent reviewer accepted it, and nothing changed since |
| `owner_decision` | It waits for a decision that only the owner can make |
| `qualified` | (Product, domain and level.) A `readiness.status` of #43 for exactly this commit says so |

`implementation` in the plan is `none`, `partial` or `prepared`. `prepared` means that engineering can add nothing more without
something from outside. It does not mean finished. Decisions have the numbers of
[`decisions.md`](../../docs/programme/decisions.md).

## States of a pull request

| State | Meaning |
|---|---|
| `ON_BASE` | Its merge or its last commit is in the history of the base |
| `SUPERSEDED` | It is not, but a later one is, with the same changes: named in the plan, or found as below |
| `NOT_ON_BASE` | Merged into another branch that did not reach the base |
| `OPEN`, `CLOSED` | As on GitHub, and not on the base |
| `UNKNOWN` | The sources disagree, a commit is missing, or a replacement could not be proven |

| History | Result |
|---|---|
| A stack merged from the top down, or an ordinary merge | All `ON_BASE` |
| A stack merged from the bottom up, each part into the branch below it | The first is `ON_BASE`. **The others are `NOT_ON_BASE`, though GitHub shows them as merged** |
| Squashed onto `main` | `ON_BASE`, through the one new commit |
| Merged into a branch that was squashed onto `main` later | `SUPERSEDED`, if the squash has exactly the changes of that branch |
| Merged into a branch that had already been squashed | `NOT_ON_BASE` |
| Merged after the base commit, or beside it | `UNKNOWN`, `merged_after_base`: take a newer snapshot |

An issue with an unknown pull request is itself unknown. `ON_BASE` for an issue says that no linked work is known to be missing. It does
not say that the issue is finished.

Acceptance is `NONE`, `OUTDATED` or `CLAIMED`. There is no "accepted": whether a reviewer is independent and still
appointed is a question for the register of #6, at the moment of use. A claim is outdated once it expires, or once newer work for the issue is on the base.

## Limits

- GitHub's answers are trusted as exported. The export is not signed.
- Issue links come from a terminal `(#123)` title suffix and the first "Refs", "Closes" or similar line in the pull request
  body. A pull request with neither is listed. No title or body is retained.
- A replacement that was adapted, or that replaces a pull request which was never merged, stays `UNKNOWN`. A person has to look.
- A squash that was edited while merging proves nothing about the branch, so what was merged into that branch stays `NOT_ON_BASE`.
- An export made before the base commit existed is refused (`captured_before_base`), and a plan written before it is
  reported (`plan_older_than_base`). Both trust the clocks of whoever committed and exported.
- One export holds at most 2,000 issues and pull requests of each kind, and a record at most 1 MiB.
