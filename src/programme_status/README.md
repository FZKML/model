# Programme status (#147)

Answers, for one exact commit of `main`: what is really on it, what is only said to be, who has to act next.
The current answer is in [`docs/programme/status.md`](../../docs/programme/status.md).

**It reads and reports. It cannot accept, close, assign, post or qualify anything.**

## Take a new snapshot

Needs a full clone, `gh`, `jq`, and the results of #27 for the last two files. Only the first command uses the network, and only to read.

```bash
bash src/programme_status/export.sh fzkml/model "$(git rev-parse origin/main)" /tmp/export
```

```bash
PYTHONPATH=src python3 -m programme_status capture --exports /tmp/export --base "$(git rev-parse origin/main)" --at "$(date -u +%FT%TZ)" --controls docs/verification/ci/matrix-93f0d20.json docs/verification/ci/evidence-93f0d20.json
```

This adds `snapshot-<commit>.json` and `report-<commit>.json` in `docs/programme/status/` and writes `status.md` again. An existing
snapshot is never replaced. After a change to `plan.json`, a new snapshot is needed: a snapshot names the plan it was made with.

To check what is committed, and whether it is about the newest `main`:

```bash
PYTHONPATH=src python3 -m programme_status --check --base "$(git rev-parse origin/main)"
```

It ends with 0 if all is well, 1 if something is stale or inconsistent, and 2 if the input is refused.

## Where each fact comes from

| Fact | Source |
|---|---|
| Merged, open, closed, checks | GitHub, as exported. Titles, bodies and names are dropped before anything is written, and extra fields are refused |
| On `main` | The history in the clone. A merged flag alone never counts |
| Replaced | `replacements` in `plan.json`, **and** the same changes in the later pull request, compared by `git patch-id --verbatim` (Git 2.39 or newer), so spacing counts: commit by commit, or as one squashed change |
| Titles, blockers, next steps | People, in `plan.json`. It is not evidence. Addresses, keys and links outside this repository are refused |
| Controls | The two matrices of #27. What only the switched-off code passed is listed apart and does not count |
| Level | `readiness.status` records of #43, if there are any |

## States of a pull request

| State | Meaning |
|---|---|
| `ON_BASE` | Its merge or its last commit is in the history of the base |
| `SUPERSEDED` | It is not, but a named later one is, with the same changes |
| `NOT_ON_BASE` | Merged into another branch that did not reach the base |
| `OPEN`, `CLOSED` | As on GitHub, and not on the base |
| `UNKNOWN` | The sources disagree, a commit is missing, or a replacement could not be proven |

An issue with an unknown pull request is itself unknown. `ON_BASE` for an issue says that no linked work is known to be missing. It does
not say that the issue is finished.

Acceptance is `NONE`, `OUTDATED` or `CLAIMED`. There is no "accepted": whether a reviewer is independent and still
appointed is a question for the register of #6, at the moment of use. A claim is outdated once it expires, or once newer work for the issue is on the base.

## Limits

- GitHub's answers are trusted as exported. The export is not signed.
- An issue is linked by the numbers after the first "Refs", "Closes" or similar in the pull request's text. A pull request without one is listed.
- A replacement that was adapted, or that replaces a pull request which was never merged, stays `UNKNOWN`. A person has to look.
- One export holds at most 2,000 issues and pull requests of each kind, and a record at most 1 MiB.
