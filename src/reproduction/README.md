# Environments and independent reruns (#31)

Answers: **did a rerun give the same result, in which sense, and was it really the same environment?**

| Question | Compares | Accepts |
|---|---|---|
| `repeatability` | Two clean runs, one operator, one environment | Equal bytes only |
| `second_operator` | Two operators, one environment | Equal bytes only |
| `cross_target` | Environments that differ only where the protocol allows it | The registered rule: bytes, values or a tolerance |
| `scientific_replication` | New data | Always `not_assessed`: a rerun cannot show it. See #32 |

A sealed delta is `FAIL` on any disagreement, otherwise `NO_DECISION`.

## Records

- **Manifest**: commit and tree, toolchains and locks per repository, locked and installed
  dependencies, flags, target, runtime, image, hardware, seeds, inputs with their split, command.
  `null` means nobody recorded it. An empty list states that there is none.
- **Protocol**: outputs, comparison rule, approval, run plan, what the second operator must not
  receive, preservation and expiry. Fixed before the first run.
- **Run**: one attempt, failed ones included.
- **Delta**: each pair, the environment fields that differ, and every problem.

## Independent rerun, step by step

1. Record a manifest for which `missing()` returns nothing.
2. Register the protocol. Somebody who will not operate a run approves the rule.
3. The first operator makes two clean runs.
4. Somebody else makes a clean run from the preserved source, locks, toolchain, image and inputs,
   without seeing outputs, results or build artifacts.
5. `compare(...)`. Keep all seven preserved roles at least until the protocol expires. After expiry
   the findings read `expired`: rerun, do not extend.

## What yields no qualification

- A changed compiler, target or other environment field starts a new comparison. Changed source,
  inputs, seeds, command or dependencies can never be allowed as a difference.
- First-operator runs outside the registered environment.
- A missing seed, split, pin or any other silence in the manifest; an unapproved dependency.
- A rule approved after a run started, or runs recorded under another protocol digest.
- An omitted attempt, a missing planned run, or a further attempt after a success. A failed attempt
  that a planned retry made good stays listed.
- One person as both operators, or an operator who approved the rule.

## What Core's pinned commit fixes

```bash
PYTHONPATH=src python3 -m reproduction --git ../fzkml \
  --commit 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf
```

It pins source, both locks and 167 external packages. It names Rust 1.85.1 and Python 3.11.14 by
version, without a digest. The lock holds two different contents for `torch 2.5.1` and lets the
platform choose. Flags, target, image, hardware, seeds and inputs belong to a run, so a commit alone
cannot supply them. That is a list of what a manifest still needs, not a defect report.

## Limits

- Operator names, times and the list of what an operator received are statements by the producer.
  A backdated time is not detectable here. Trusted collection belongs to #21, verification to #24.
- Values are compared as given. Nothing here derives them from the output bytes.
- No build, run or rerun took place. All runs in the tests are invented.
- The private research reference R5-04 was not available. Nothing here is based on it.
