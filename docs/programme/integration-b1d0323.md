# Integration rehearsal at b1d0323 (#232)

The [machine-readable audit](status/integration-b1d0323.json) covers all 59 historical PRs
at `b1d0323fa6237c214c6548a4af31af9ead2faccf`. Every final head is reachable from that
commit. The separate merge objects for #176 and #187 are off-base. Their final heads
provide the reachability proof. There were no open PRs at capture and the proposed
merge queue is empty. The audit uses the archived order from [#254](https://github.com/FZKML/model/pull/254),
whose staging merge `a75b6729b11c1345ac0b93afc01de5e6ebdc897f` is off-base.

| Evidence | Result |
| --- | --- |
| Current final-head plan | 59 already in base, zero duplicate final heads, zero new candidates. Two runs with the same arguments produced byte-identical receipts. |
| Historical merge trees | 30 reachable prefixes. The first conflicting prefix is 31 (#224 after #175) at `tests/fixtures/readiness/valid/status-frozen.json`. Git did not reach the remaining 28 prefixes. |
| Stated dependencies | Nine of eleven are true ancestry relationships for the final heads. #223 → #230 is present for the archived #223 head. #225 → #226 remains a declared ordering dependency with no ancestry proof. |
| Shared commits and schemas | The archived audit identified 181 shared ancestor objects. The current final heads are all distinct. No previously published schema paths were modified or deleted from the historical base to the current pin. |
| Fixture drift replay | #124 first introduces two stale `ci_report` files after #99. #139 produces a clean final prefix. The replay starts with one pre-existing stale `walk.json` and takes 106.5 seconds locally. |
| Test definitions | #229 added rejection for overwritten test definitions after the #219 test-runner changes. The #142 integration regression checks attribution and ensures a failing final tree remains visible. |
| Current check results | [Hosted run 53158893152](https://github.com/FZKML/model/actions/runs/53158893152) passes Python 3.11 in 12m07s and Python 3.13 in 9m40s. Four archived merge-check outcomes are failed and 40 are unknown. Neither category substitutes for checks at the current pin. |

[#231](https://github.com/FZKML/model/pull/231) changed the hosted job limit from 10 to
20 minutes. The current Python 3.11 hosted job exceeds the previous limit. These runs
show that the earlier limit would stop at least one current job. Comparing with the
historical 5m21s observation would require matched trees, runners, dependencies and test
selection. Keep the existing limit and investigate a slowdown using matched step timings
before any further timeout change.

## Reproduce

Use the full history and the exact objects named in the audit. On a single-branch clone,
restore any missing historical objects using the read-only recipe in #251. The commands
below extract the exact argument order from the audit. Set `TMPDIR` to an existing
writable directory outside any Git checkout for the trusted generator run.

```bash
audit=docs/programme/status/integration-b1d0323.json
for variant in current archived fixture_rehearsal; do
  base=$(jq -er --arg variant "$variant" '.receipts[$variant].payload.base.commit' "$audit")
  at=$(jq -er --arg variant "$variant" '.receipts[$variant].envelope.created_at' "$audit")
  mapfile -t heads < <(jq -er --arg variant "$variant" '.receipts[$variant].payload.candidates[].commit' "$audit")
  options=()
  for head in "${heads[@]}"; do options+=(--candidate "$head"); done
  if [[ $variant == fixture_rehearsal ]]; then options+=(--trusted); fi
  result=0
  python3 tools/integration_check.py --base "$base" --at "$at" \
    --report "$TMPDIR/$variant.json" "${options[@]}" || result=$?
  printf '%s exit %s\n' "$variant" "$result"
done
```

The expected exit statuses are 0, 1 and 1. The first two commands only inspect Git
objects. The trusted replay runs the generators, and its status includes the bad earlier
prefixes even though the last prefix is clean. The historical prefix runs did not execute
the full test suite. The hosted checks apply to the pinned integrated tree.
Independent acceptance remains `NOT_OBTAINED`. If new PRs appear, regenerate the
queue from live heads and start with a clean baseline on both supported Python versions.
