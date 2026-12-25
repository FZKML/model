# Review packet: hardware

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Does the evidence classification keep emulator, cloud and board results apart, and is the OS repository's plan for the reference board enough to support a claim of a physical boot?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |
| FZKML/fzkml-os | `d08dab5e2708404483e1245f33223eed7237a7ba` |

A review covers these commits only.

## Scope in this repository

- `schemas/machine/`
- `src/os_assurance/`
- `src/os_assurance/boot/`

## Expertise needed

x86-64 platform bring-up: UEFI and BIOS, ACPI, serial consoles, firmware versions, lab record keeping.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| fzkml-os | `docs/hardware/acceptance.md` | host, emulator and physical evidence |
| fzkml-os | `docs/hardware/lab-checklist.md` | what a person does at the board |
| fzkml-os | `docs/hardware/reference-x86_64.md` | the reference board |
| fzkml-os | `tools/hardware/records.py` | record format and checks |
| fzkml-os | `boot/uefi` | UEFI loader |
| fzkml-os | `boot/bios` | BIOS loader |
| model | `src/os_assurance/boot/__init__.py` | the classification |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 tools/run_tests.py test_machine
# In an OS checkout. Host tests only, no board:
python3 tools/hardware/test_records.py
```

## Accept only if

1. No emulator, cloud or hosted record can be classified as physical.
2. The lab checklist names firmware, board revision, image digest and an unedited serial log.
3. Each axis that reads `ABSENT` really has no evidence.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- **No physical record exists.** This part of the question cannot be answered yet.
- The board, a Supermicro X11SCL-IF, was reported as arrived on 2026-12-23. Nothing has been measured on it.
- Someone who lies about the hardware is caught only by provenance and a second look.
- The G1 emulator records are for kernel `7abffc7c`, which is older than this revision, and are not signed.
