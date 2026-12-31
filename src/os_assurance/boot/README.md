# Boot and machine evidence (#34)

`record` seals one build or run. `classify` names the highest level it shows and what stays open.
Schemas: `schemas/machine/`.

| Level | Needs | Does not show |
|---|---|---|
| `HOST_COMPILATION` | Compiled, or a host tool ran | That it links or runs on the target |
| `TARGET_LINKING` | Linked for the target | That it runs |
| `STUB_EXECUTION` | A test stub ran | Anything about the kernel |
| `EMULATOR_BOOT` | Firmware handed over | That the kernel started |
| `KERNEL_ENTRY` | Loader, kernel digest, entry and kernel banner, in order | That the kernel works |
| `FUNCTIONAL_MILESTONES` | All eleven milestones, clean end, tests passed and none failed | Real hardware |
| `PHYSICAL_OBSERVATION` | A real kernel on a board with id, firmware revision, operator and procedure, and its banner was seen | Any other board, firmware or image |

Physical is a different kind of evidence, not the top step of the emulator ladder. Claiming either for the
other fails. Every level excludes isolation and security.

## Refusals

| Code | Cause |
|---|---|
| `emulator_as_physical` | A known emulator's name in any board or harness field, or no vendor firmware |
| `kernel_digest_not_observed` | A loader digest without the milestone that prints it |
| `environment_mismatch` | Board and emulator fields do not fit the environment |
| `image_digest_conflict`, `kernel_digest_conflict` | Built, packed and loaded bytes differ |
| `milestone_out_of_order`, `milestone_repeated` | Wrong order, or the machine started over |
| `stub_as_kernel`, `unbound_run`, `firmware_mismatch` | As named |

A run that timed out, reset or panicked is kept. After a reset, record the first pass and set
`termination` to `reset`. A board counts only if it is in the caller's list of measured machines;
otherwise the reason is `board_not_measured`, or `wrong_machine` if model or firmware differ.

`same_kernel` compares a UEFI with a BIOS run. It returns no answer, not "no", if a loader did not print
the digest. `applies_to` stops a result from being used for another machine, firmware or kernel.

## Eight questions, eight answers

`dossier` takes one source commit, kernel digest, target and set of pinned firmware, and answers each question
apart from the others:

| Question | Answered by |
|---|---|
| `compilation` | The kernel compiled or linked from this commit |
| `hosted_tests` | A host tool's tests passed. Never about the kernel |
| `emulator_boot` | The kernel's banner in an emulator |
| `boot_milestones` | All eleven milestones in an emulator, with tests passed and none failed |
| `firmware_configuration` | Emulator runs on the pinned firmware. A path nobody ran is named |
| `hardware_identity` | A measured board with provenance |
| `native_workload` | A native run (#36) inside a completed kernel run with matching environment and target. Physical evidence also needs a measured board and provenance |
| `physical_observation` | The kernel's banner on such a board |

States: `ABSENT`, `STALE` (there are records, about another build), `FAILED`, `CONFLICTING`, `OBSERVED`,
`ACCEPTED` (by someone else). `require` refuses a claim about another commit, kernel or target, or one
that was not answered.

A record is left out, with a reason, if it is about something else: `kernel_revision_changed`,
`kernel_digest_changed`, `target_mismatch`, `firmware_stale`, `firmware_digest_missing`,
`firmware_not_pinned`, `source_not_clean`, `source_state_unknown`, `negative_test`. One clean commit that
gave two kernels is `kernel_not_reproduced`.

## Reading OS records

`from_os_run` takes an `evidence-v1` record and its serial log. The log has to match the size and digest in
the record. Milestones, the loader's kernel digest and test results come from the log, so nobody has to
be believed about them. A panic or a count that differs is `serial_contradicts_record`. No line is kept.

Evidence format 1.1.0 keeps three things the OS records and 1.0.0 dropped: `source_clean`, `pinned` and
`expected_failure`. A kernel that rightly stops on a damaged input is a `negative_test`, not a boot.

## State of the OS at `d08dab5e2708404483e1245f33223eed7237a7ba`

The milestones follow `tools/ci/milestones.py` and `docs/hardware/acceptance.md`. The OS keeps seven G1
records in Git, for commit `7abffc7c655089c39215db20e7afbeebf614d540`. All seven were read:

| Records | Level | Decision |
|---|---|---|
| `g1-ovmf-suite`, `g1-seabios-suite` | `FUNCTIONAL_MILESTONES`, 18 tests passed | `NO_DECISION`, not independently accepted |
| `g1-ovmf-diagnostics`, `g1-seabios-diagnostics` | `KERNEL_ENTRY`, one named test passed | `NO_DECISION` |
| `g1-reject-magic`, `-overlap`, `-version` | `EMULATOR_BOOT`, `negative_test` | `NO_DECISION` |

The dossier for that commit has `emulator_boot`, `boot_milestones` and `firmware_configuration` `OBSERVED`
on both firmware paths, and everything else `ABSENT`. **For current main all three are `STALE`**, because
kernel source changed after the runs. The OS says the same of gate G1: prepared, not signed.

On the current read-only OS pin, the G1 emulator-evidence PR and the G1.1 lab
checklist PR have both merged to `main`. Those states describe changes to the
repository. Physical readiness still requires a current named-board observation.
[OS pin](https://github.com/FZKML/fzkml-os/tree/cf529ba4f9c3a0a245903584c3d9241c66344af0) · [G1 evidence](https://github.com/FZKML/fzkml-os/pull/170) · [Lab checklist](https://github.com/FZKML/fzkml-os/pull/171)

- The reference board has arrived and is not measured, so no physical claim is possible today.

## Replay

```bash
python3 tools/run_tests.py test_machine
```

## Limits

- The emulator and cloud check looks for known names. Someone who lies about the hardware is caught only by
  provenance and independent acceptance.
- With `from_os_record` alone, milestones are what the caller says. Use `from_os_run`.
- A log shows what was printed. It does not show who ran it, or that the machine was real.
- The kernels in the G1 records are built with the `qemu-test` feature. The OS record does not say so, and a
  release build is another kernel.
