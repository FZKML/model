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

## State of the OS at `44a322f956139b5df3884e0f11c539305d2ccea2`

- The milestones and their order follow `tools/ci/milestones.py` and `docs/hardware/acceptance.md`.
- `from_os_record` reads the OS `evidence-v1` format. **No real record was classified:** they are
  artifact bodies, which this work does not download.
- The reference board has arrived and is not measured, so no physical claim is possible today.

## Replay

```bash
python3 tools/run_tests.py test_machine
```

## Limits

- The emulator and cloud check looks for known names. Someone who lies about the hardware is caught only by
  provenance and independent acceptance.
- `serial` is a digest. Milestones are what the caller read from it.
