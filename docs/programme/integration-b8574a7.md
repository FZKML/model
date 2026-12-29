# Integration train reconciliation (#232)

The live capture on 2026-12-29 found zero open pull requests and 76 open issues. This audit pins `main` to
`b8574a7873a310e70871a736348da16551399597`. Every one of the 59 historical heads, #173 through #231, is
reachable from that commit. The merge queue for the historical train is empty. The
[dependency graph](status/integration-b8574a7.json) records head and base SHAs, tree IDs, repeated commits,
GitHub check conclusions, stack targets and the first main commit that contained each head.

## Dependencies and disposition

Keep the stated order, GitHub's target branch and Git ancestry as three distinct facts. Nine of the eleven
requested orderings are ancestry edges at the final heads. The two exceptions were:

- **#223 → #230.** #230 contained the earlier #223 head `966bed8d`, but its target was #195 and it did not
  contain the final #223 head `8e8f3c0b`. Both sides reached main when #223 was merged and #248 then brought in #230.
- **#225 → #226.** The final #226 head did not contain #225. Main incorporated #226 first and #225 second.
  Both semantic-retrieval and specialization-plan entries are present in the domain map and the affected
  review packets at the pin. This shows that the registrations survived. Domain appointments are still open under #6.

#176 and #187 targeted #173. Their heads reached main through #195, although their GitHub merge commits are
outside main's reachable history. #228 targeted and reached main through #223. #230's GitHub merge into the
older #195 branch reached main later through #248. Exact reachability is why the graph can account for all
59 heads without treating a GitHub merged flag as proof.

The graph contains 181 commits that appear in more than one historical head's history after the baseline.
Each final head SHA is distinct. The data-only plan at the new pin marked all 59 as `in_base`, with no new
candidate commits. Comparing `schemas/` with the historical baseline found no tracked schema removals or
in-place edits. Two runs with the same report timestamp produced byte-identical sealed plans.

## Rehearsed collisions

The historical base was `39bb59d56e83832aeec32e1b700e8aba01391546` with tree
`b196f6823f1f7c7539ad58f705f08adaeff90a18`. Historical inputs below are the captured heads in
[the earlier snapshot](status/snapshot-39bb59d-2.json), even when their final heads changed.

The graph also preserves a dependency-ordered data-only rehearsal of all 59 entries. It uses captured
heads where available and marks the remaining entries as final heads. The first incompatible prefix ended
at #224, position 31, on the readiness fixture that #175 also changed. The 28 later positions were
unreached in that historical order. The current-pin reachability check accounts for all of them.

| Order | Earliest incompatible step | Result at pinned main |
|---|---|---|
| #209, #225 | #225 conflicts in `docs/review/packets/machine_learning.md` and `docs/review/packets/rights.md` | Both registrations are present |
| #224, #175 | #175 conflicts in `tests/fixtures/readiness/valid/status-frozen.json` | The resolved fixture passes regeneration checks |
| #182, #220 | #220 makes two semantic-overlay fixtures stale without a Git conflict | #245 regenerated both files |
| #91, #99, #124, #139 | #124 first makes two CI-report fixtures stale. The baseline programme walk is already stale | The replay's #139 prefix is clean |

#219 restored separation tests previously hidden by duplicate definitions. #229 made the full offline runner
fail before discovery when one definition hides another. Both are on main. The new rehearsal tooling under
#142 can exercise the full runner on each reached prefix to detect failures that a later candidate repairs.

There is no open historical branch whose author needs to resolve a conflict at this pin. For a future conflict,
the author of the later overlapping change should compare both implementations and regenerate the affected
fixtures from the resolved sources. Start a new rehearsal if a head or base changes.

To repeat the pinned data-only check with the #142 tooling, fetch the PR heads and run from the repository root.

```bash
git fetch --no-tags origin main '+refs/pull/*/head:refs/audit/pull/*'
graph=docs/programme/status/integration-b8574a7.json
args=()
while IFS= read -r head; do args+=(--candidate "$head"); done < <(jq -r '.pulls[].head' "$graph")
python3 tools/integration_check.py --base "$(jq -r '.pinned_main.commit' "$graph")" \
  --at 2026-12-29T12:06:00Z "${args[@]}"
```

## Checks and the #231 timeout

The final head of each historical PR has both successful retained checks. The final #228 head passed, but its
separate merge commit `50a87877724c7da9c92941574aa0f373f5b4dada` failed the 3.13 job after 6m16s. This is a
distinct failure from an older #228 head `2bab4662`, which passed on 3.11 in 8m01s and had its 3.13 check
cancelled after 10m06s. Both jobs on an even earlier head `56171c9b` were cancelled near ten minutes.
[Older #228 run](https://github.com/FZKML/model/actions/runs/52210075178)
[Separate merge run](https://github.com/FZKML/model/actions/runs/52297977583)

#231 changed the job limit from 10 to 20 minutes and did not change the command. The pinned main push ran
the offline command in 6m31s on Python 3.11 and 5m52s on 3.13. These jobs cover a different tree and cannot
isolate a performance regression on the earlier branch. They show that the pinned tree completes within the
original limit on both GitHub runners. No expiry metadata was supplied for the retained checks.
[Pinned main CI](https://github.com/FZKML/model/actions/runs/52408042116)

## Programme and subsequent changes

[#147](https://github.com/FZKML/model/issues/147) records implementation, Git ancestry, tests, independent
acceptance, and qualification in the programme snapshot against the same main commit. In that capture,
63 issues had merged code and passing synthetic checks, and zero had independent acceptance claims or a
qualification. All 13 independent-review domains remain unfilled. Six CI controls were exercised on the
collector, and six were exercised only in switched-off code. #43 remains L0 blocked and L1–L5 unqualified.

The proposed order for the new work is the #142 tooling change, the #147 status refresh, then the #232 audit
record. The patches touch disjoint paths. The #232 record relies on the #142 command behavior and #147 evidence.
Each draft needs review for its exact change. The #2 DCO decision remains open. The unrelated pilot and
operational qualification work remains in its own issues.
[Off-main merge object follow-up](https://github.com/FZKML/model/issues/251)
