# Isolation boundaries (#35)

Maps each boundary to the checks that would show it, for one exact kernel, machine and device profile.
Schemas: `schemas/isolation/`.

**A boot shows no isolation.** A matrix that holds only a successful boot is `UNKNOWN` everywhere.

| State | Meaning |
|---|---|
| `UNKNOWN` | Nothing usable is known |
| `UNMEASURED` | Someone states that the check was not run |
| `FAILED` | At least one violation was seen. It outweighs any pass. If its run record is missing, the control is `UNKNOWN` |
| `DEMONSTRATED` | The producer's check held |
| `INDEPENDENTLY_VERIFIED` | Someone else accepted that exact observation |

A boundary has the state of its weakest control. The matrix is `PASS` only if every control is
independently verified. That is not possible in an emulator, because two controls need real hardware.

## Boundary to evidence

Controls come from OS ADRs 0002 and 0006 to 0009 at `d08dab5e2708404483e1245f33223eed7237a7ba`, and from
OS issues 72 and 73. ADR 0007's invariants I1 to I9 each have one. I10 is about how the kernel stores a
capability and cannot be seen from outside, so it is left to the host proofs the ADR plans.

| Boundary | Control | What has to hold | Where |
|---|---|---|---|
| `address_space` | `wx_exclusive` | No page is writable and executable | Either |
| `address_space` | `cross_domain_access_denied` | A process that touches another process's or the kernel's memory faults | Either |
| `address_space` | `user_pointer_validated` | A syscall refuses a pointer outside the caller's memory | Either |
| `capability` | `rights_never_grow` | I1: no operation adds rights to a capability | Either |
| `capability` | `stale_handle_rejected` | I4: a revoked capability and everything derived from it stop working before revoke returns | Either |
| `capability` | `quota_enforced` | I8: charges never exceed a process's quota | Either |
| `ipc` | `ipc_rights_checked` | Send and receive without the right fail | Either |
| `ipc` | `ipc_peer_death_reported` | A caller is woken with an error when its server dies | Either |
| `interrupt` | `irq_not_lost` | An MSI that arrives before the acknowledge is still signalled | Either |
| `interrupt` | `irq_unbound_on_revoke` | A revoked interrupt line is masked and reaches nobody | Either |
| `driver` | `mmio_window_enforced` | A driver cannot reach registers outside its windows | Either |
| `driver` | `device_page_exclusive` | Two processes cannot map one device page | Either |
| `dma` | `dma_pool_required` | DMA memory needs the pool capability and stays within its quota | Either |
| `dma` | `bus_master_off_by_default` | No function without a running driver can master the bus | Either |
| `iommu` | `stray_dma_blocked_emulated` | The emulator's IOMMU model blocks DMA to an unmapped page | Emulator only |
| `iommu` | `stray_dma_blocked_physical` | This machine's IOMMU blocks DMA to an unmapped page | Physical only |
| `persistence` | `emulated_stop_consistent` | Storage is consistent after the emulator is stopped mid-write | Emulator only |
| `persistence` | `power_cut_consistent` | Storage is consistent after power is physically cut mid-write | Physical only |
| `recovery` | `driver_restart_clean` | A killed driver restarts and its client sees one restart | Either |
| `recovery` | `unstoppable_device_quarantined` | A device that will not stop is not restarted | Either |
| `process_lifecycle` | `teardown_frees_and_zeroes` | A dead process leaves no object, and its frames are zeroed before reuse | Either |
| `process_lifecycle` | `fault_reaches_supervisor` | A fault stops only its process and reaches the supervisor | Either |
| `address_space` | `kernel_text_protected` | Kernel text and constants cannot be written, and kernel data cannot be run | Either |
| `address_space` | `kernel_stack_guarded` | A kernel stack overflow faults on an unmapped page and is reported | Either |
| `capability` | `badge_fixed` | I2: a badge that was set never changes, and copies keep it | Either |
| `capability` | `window_never_grows` | I3: a capability's window stays inside its parent's window | Either |
| `capability` | `other_tables_out_of_reach` | I5: a process changes only its own table, or one it holds CONTROL on | Either |
| `capability` | `failed_call_changes_nothing` | I6: an operation that fails leaves tables, objects and quotas as they were | Either |
| `capability` | `no_ambient_authority` | I9: a new process holds exactly what was placed in its table | Either |
| `process_lifecycle` | `object_ends_with_its_original` | I7: an object exists only while its original and its charged process exist | Either |
| `driver` | `kept_resources_withheld` | No capability covers a resource that the kernel keeps | Either |

## Cases: exactly what has to be shown

`cases.json` breaks each control into cases, and names the kernel's own test for a case where the OS has one.
A control is assessed only when **every** case was seen to hold. Otherwise it is `UNKNOWN`, with
`cases_missing` and the list of them. One violated case makes it `FAILED`.

`from_serial` takes the results from the serial log that the machine record names, so nobody states them by
hand.

## The text a control was read from

`cases.json` holds the digest of every ADR section used. `specification` compares them with the ADRs of the
commit a kernel was built from. If a section changed or is missing, nobody has read the new text for this
module yet, and nothing can be shown to hold (`specification_changed`). Violations still count.

| OS commit | Current | Changed or missing |
|---|---|---|
| `44a322f9`, the earlier pin | 28 of 31 | 3: ADR 0008 "Endpoints" and "Reports" were amended |
| `7abffc7c`, the G1 runs | 15 of 31 | 16: ADR 0009 was not merged yet, and the same two sections |
| `d08dab5e`, this pin | 31 of 31 | None |

## State of the OS at `d08dab5e2708404483e1245f33223eed7237a7ba`

| Implementation | Controls |
|---|---|
| `implemented`: the kernel has code and a test for each case | `kernel_text_protected`, `kernel_stack_guarded` |
| `partial` | `wx_exclusive`: the kernel's own tables only |
| `absent`: decided in an ADR, no code | The other 28. There is no user space, capability table, IPC or driver |

**Every control is `UNKNOWN` for the real OS today.** The G1 records in the OS repository show one case,
`kernel_tables_walked` on both firmware paths. The tests for the two implemented controls run in OS CI,
but no record of them is kept in Git.

## Source inventory at the newer OS pin

The newer source tree contains process, scheduling, IPC and device authority
paths beyond the earlier ADR snapshot. These paths locate code for a later
review. The matrix still needs case-level observations for the selected kernel,
device profile and recovery stimulus.

| Area | Source paths |
|---|---|
| Virtual memory | `kernel/src/vm.rs`, `crates/fzkml-paging` |
| Process lifecycle and scheduling | `kernel/src/process.rs`, `kernel/src/sched.rs`, `services/init` |
| Capabilities and messaging | `kernel/src/caps.rs`, `kernel/src/ipc.rs`, `crates/fzkml-cap`, `crates/fzkml-ipc` |
| Device authority and interrupt delivery | `kernel/src/devmap.rs`, `kernel/src/irq.rs`, `crates/fzkml-pci` |
| Fault handling and recovery | `kernel/src/exceptions.rs`, `crates/fzkml-supervise` |

[Pinned FZKML OS tree](https://github.com/FZKML/fzkml-os/tree/cf529ba4f9c3a0a245903584c3d9241c66344af0) · [OS IPC PR](https://github.com/FZKML/fzkml-os/pull/190)

## When an observation counts

The machine record it came from (#34) must be supplied. Kernel, machine, environment and, for device
controls, the device profile must match, and the kernel's banner must have been seen in that run.
An observation must be dated between its machine record and the matrix assessment.
Even a well-formed negative test or an explicitly unclean build cannot demonstrate a control.

To show that a control **held**, also:

- the run ended normally without failed tests, and a board is measured and has provenance;
- the kernel was built from the commit whose ADRs were compared, and their text is current;
- the observation names its cases. Format 1.0.0 did not.

A violation counts without these. Otherwise the control stays `UNKNOWN` with a reason, such as
`device_profile_changed` or `run_does_not_match`.

Faults have to be the right kind. Stopping an emulator is not a power cut, and a clean run is neither
(`wrong_stimulus`).

## Trusted components

CPU, firmware, loader, kernel and management controllers are always trusted. DMA devices and drivers are
trusted too, until `stray_dma_blocked_…` is independently verified for that environment (OS ADR 0002).

## Replay

```bash
python3 tools/run_tests.py test_isolation
```

## Limits

- The control list is this module's reading of the ADRs. A kernel reviewer has to confirm that it is
  complete. Side channels are not in it.
- The cases are this module's reading too. A case that held shows that case on that run, not every input.
- An `absent` control can still be given hand-made observations. Whoever accepts them has to ask what ran.
- A kernel that runs these tests is built with the `qemu-test` feature. A release kernel is another kernel.
