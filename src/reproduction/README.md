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
- **Run**: one attempt, failed ones included. Version 1.1.0 adds time and memory used, or `null` when nobody
  measured. They never decide a comparison.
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

## Rehearsal on one machine

```bash
PYTHONPATH=src python3 -m reproduction.rehearse
```

It records a manifest of the machine it runs on, fixes a protocol, runs `reference.py` twice in clean
processes without environment variables, and compares. `reference.py` adds the same 4,096 synthetic
numbers in four formats and reports the exact error of each sum in units of 2^-40:

| Format | Error of the sum | Change when added backwards |
|---|---|---|
| binary32 | 71394721792 (about 0.065) | -42949672960 (about -0.039) |
| binary64 | 0 | 0 |
| fixed point, 1/16 | -237842923520 (about -0.216) | 0 |
| fixed point, 1/65536 | -42663936 (about -0.00004) | 0 |

These values are expected on every machine, since IEEE 754 fixes each step to the last bit.

**What the rehearsal cannot give.** The delta reports `no_evidence` even when both runs agree, because
nobody approved the rule, no second operator took part, and a container image cannot be proved from
inside. `--image NAME@sha256:...` records what the person who started the container says.

**For the second operator:** check out the same commit, run the command above, and compare only after
your own output is preserved. Do not look at the table first.

## What Core's pinned commit fixes

```bash
PYTHONPATH=src python3 -m reproduction --git ../fzkml \
  --commit 43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37
```

It pins source, both locks and 167 external packages. It names Rust 1.85.1 and Python 3.11.14 by
version, without a digest. The lock holds two different contents for `torch 2.5.1` and lets the
platform choose. Flags, target, image, hardware, seeds and inputs belong to a run, so a commit alone
cannot supply them. That is a list of what a manifest still needs, not a defect report.

## Limits

- Operator names, times and the list of what an operator received are statements by the producer.
  A backdated time is not detectable here. Trusted collection belongs to #21, verification to #24.
- Values are compared as given. Nothing here derives them from the output bytes.
- No product build, model or dataset was run. The rehearsal runs one small synthetic calculation. All
  other runs in the tests are invented.
- Peak memory is that of the largest child process so far, so a later smaller run shows the same figure.
- The private research reference R5-04 was not available. Nothing here is based on it.
