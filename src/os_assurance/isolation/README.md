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

Controls come from OS ADRs 0002 and 0006 to 0009 at `44a322f956139b5df3884e0f11c539305d2ccea2`, and from OS issues 72 and 73.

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

**Every control is `UNKNOWN` for the real OS today.** No observation was supplied. `drivers/` and
`services/` hold only a README, so most of these checks have nothing to run against yet. The OS documents
an in-guest test that no page is writable and executable. A record of that run would make
`wx_exclusive` `DEMONSTRATED` in the emulator, and nothing else.

## When an observation counts

The machine record it came from (#34) must be supplied, and kernel, machine, environment and, for device
controls, the device profile must match. The kernel's banner must have been seen in that run. To show that a control held, the run must also have ended normally without
failed tests, and a board must be measured and have provenance. A violation counts without these. Otherwise the control stays `UNKNOWN` with a reason, such as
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
- One check that held shows that case, not every case.
