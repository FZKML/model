# Evidence receipts

A producer receipt says what someone ran at one commit and what they saw. It is not a verdict:
`independent_acceptance` can only be `NOT_OBTAINED`. Acceptance records belong to #24, reviewer
eligibility to #6.

Create one from a clean checkout:

```bash
python3 tools/check.py --receipt out/receipt.json
```

- It names the exact commit and tree. If either changes, the receipt is void.
- It keeps digests of captured output, not the output, which can contain private paths.
- It lists what was not run. A skipped test is listed there and never counted as run.
- `out/` is ignored by git, because a commit cannot contain a receipt for itself. Quote the receipt
  digest and results in the pull request.
- Missing or contradictory evidence means `NO_DECISION`.
