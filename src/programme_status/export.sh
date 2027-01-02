#!/usr/bin/env bash
# Export issue, pull request and check states for one commit. Reads GitHub, changes nothing there.
# Titles, bodies and names are dropped here, before anything is written.
# Usage: export.sh <owner/repository> <full base commit> <empty folder>
set -euo pipefail
repo=$1 base=$2 out=$3
mkdir -p "$out"
[ -z "$(ls -A "$out")" ] || { echo "folder is not empty" >&2; exit 2; }

pages() { # name, query, jq filter for one item
  local page=1 size
  while :; do
    gh api "repos/$repo/$1?state=all&per_page=100&sort=created&direction=asc&page=$page" -q "[.[]|$2]" > "$out/$1-$page.json"
    size=$(jq length "$out/$1-$page.json")
    [ "$size" -eq 100 ] || break
    page=$((page + 1))
  done
}
pages issues '{number, state, is_pull: has("pull_request")}'
# Keep the numbers from a terminal title suffix and the first explicit reference line.
pages pulls '{number, state, merged: (.merged_at != null), base: .base.ref, head: .head.sha, merge_commit: .merge_commit_sha,
  links: (([(.title // "") | scan("\\(#([0-9]+)\\)$")[0] | tonumber] +
    [(.body // "") | match("(?i)\\b(refs?|closes|fixes|resolves|part of)\\b[^\\n#]{0,12}#[0-9][^\\n]*").string
    | gsub("(?<a>[0-9])\\. .*"; .a) | scan("#([0-9]+)")[0] | tonumber]) | unique)}'

checks() {
  gh api "repos/$repo/commits/$1/check-runs?per_page=100" -q "{commit: \"$1\", conclusions: [.check_runs[].conclusion]}"
}
export -f checks; export repo
{ echo "$base"; jq -r '.[] | .head, (select(.merged) | .merge_commit)' "$out"/pulls-*.json; } | sort -u |
  xargs -P 8 -I{} bash -c 'checks {}' | jq -s 'sort_by(.commit)' > "$out/checks.json"
jq -r '.[] | select(.state == "open") | .number' "$out"/pulls-*.json | while read -r number; do
  gh api "repos/$repo/pulls/$number" -q '{number, conflict: (if .mergeable == null then null else (.mergeable | not) end)}'
done | jq -s . > "$out/conflicts.json"
