# Where models and hostile jobs run (#22)

**Decision: `NO_DECISION`.** Nothing has been measured and no independent person has reviewed this.
**Recommended for a trial:** keep the Mac as control and inference host, and run hostile jobs in one KVM
microVM per run on a separate bare-metal Linux server that holds nothing of value.

This document buys, installs and starts nothing. Until a containment decision exists, the runner of #21
accepts only a mock.

Every number below is one of three kinds. **Measured** means by us: there are none. **Published** means a
vendor or project says so. **Estimated** means calculated here.

## Two separate questions

| | Trusted host | Execution host |
|---|---|---|
| Holds | Keys, policy, records, models, prompts | Nothing that is needed again |
| Runs | Broker, gateway, inference, review | Parsers, builds, tests, proof checkers, emulators |
| Input | Approved records | Hostile bytes |
| If taken over | Everything is lost | Rebuild it |

They must not be the same machine. An isolated guest on the trusted host is one escape away from the keys.

## Isolation candidates

Six guarantees are required: own guest kernel, reset, no host credentials, only approved devices, and
network and limits enforced outside the guest. One "no" disqualifies. A vendor's statement counts as
unknown until measured here. Facts: [`candidates.json`](candidates.json). Rule:
[`evaluate.py`](evaluate.py).

| Candidate | Result | Why |
|---|---|---|
| `container_on_linux` | DISQUALIFIED | Shares the host kernel. Useful only as an extra layer inside a guest |
| `guest_on_control_mac` | DISQUALIFIED | The host holds keys |
| `guest_on_separate_mac` | UNKNOWN | Possible fallback for arm64 Linux jobs |
| `kvm_microvm_bare_metal` | UNKNOWN | **Try first** |
| `kvm_microvm_nested` | UNKNOWN | Firecracker says it is not well tested with this, and recommends bare metal for production |
| `physical_machine_reimaged` | UNKNOWN | Strongest separation, slowest reset. For the few jobs a guest cannot run |
| `gpu_server_shared` | DISQUALIFIED | Holds models, and a GPU in a worker is not approved |

## What each layer adds to the risk

| Layer | KVM microVM on Linux | Linux guest on a Mac | Physical machine |
|---|---|---|---|
| Host kernel | Linux with KVM. Patch kernel and microcode | macOS, updated by Apple | Same machine as the job |
| VMM | Firecracker with its jailer, or Cloud Hypervisor | Apple's Virtualization framework, closed source | None |
| Firmware | Outside the guest | Outside the guest | **Reachable by the job.** Erasing the disk does not reset it |
| Emulated devices | Few. Only a disk and serial output are needed | Chosen by the framework and tool | Real devices |
| Shared folders | None. Input is a read-only disk image | Turn off. The tools offer them | None |
| GPU | None. Firecracker's passthrough is a developer preview | None | None |
| Snapshots | Never resume one twice: Firecracker calls that insecure, because random seeds and tokens repeat | Same rule | Not used |
| Memory return | With the guest | Apple's tool does not return freed memory until the guest stops | Not applicable |

**QEMU for KOS.** Emulation uses software emulation (TCG) inside the guest, with no `/dev/kvm`. Firecracker
recommends turning nested virtualization off on the host. On a Mac, nested virtualization needs an M3 or
later and macOS 15, and is not needed here. TCG is slower; by how much is unknown.

## Inference candidates

| Candidate | Memory | Bandwidth | Use |
|---|---|---|---|
| Existing Mac mini or Mac Studio | **Unknown.** See the inventory below | Unknown | Start here. It costs nothing |
| Mac mini, M5 Pro | Up to 64 GB | 307 GB/s | One medium model |
| Mac Studio, M5 Max | Up to 128 GB | 460 GB/s (32-core GPU), 614 GB/s (40-core GPU) | One large or two medium models |
| Mac Studio, M5 Ultra | 96 to 512 GB | 1.2 TB/s | Very large models |
| NVIDIA DGX Spark | 128 GB | 273 GB/s | CUDA software on a small machine. No faster than a Mac by bandwidth |
| NVIDIA RTX PRO 6000 Blackwell | 96 GB | 1,792 GB/s workstation, 1,597 GB/s server | Many parallel requests, with vLLM on Linux |

All published, seen on 2026-12-24 **through a search service, not on the vendor pages**, which this session
could not open. Memory options per chip were contradictory for the M5 Max. Check the vendor's page before
relying on any row. Prices were not collected.

Recommendation: no purchase. Measure the existing Mac first. Consider an NVIDIA host only if queue delay
from #40, not single-request speed, is the measured bottleneck.

### Inventory the existing Mac

The configuration is not known here. The owner can run this and share only these four values, because the
full report contains a serial number:

```bash
sysctl -n machdep.cpu.brand_string hw.memsize hw.ncpu && sw_vers -productVersion
```

## Next documents

- [Sizing](sizing.md): how much memory and how many workers.
- [Measurement plan](measurement-plan.md): what to measure, declared before measuring.
- [Qualification](qualification.md): exact commands and what each result must be.
- [Owner decision](owner-decision.md): which machine to try first. **Waiting for the owner.**

## Rollback

The trial changes nothing that later work depends on.

1. Stop admitting work (budget of #40, or an incident stop of #5).
2. Cancel leases (#20) and destroy workers (#21).
3. Revoke the image signer and the host's enrolment. Advance the policy epoch.
4. Erase the execution host. It holds no needed data by design.
5. Go back to the mock backend. Broker, records and inference on the Mac keep working.

## What would invalidate this

A measurement that contradicts a published figure; a worker job that needs a GPU, network or nested KVM; an
escape in the chosen VMM without a fix; the Mac's inventory; a profile change in #21. A decision names exact
host, kernel, VMM, image and profile revisions, and ends when any of them changes.

## Sign-off still needed

Independent review by someone who did not write #21 or this document: **NOT_OBTAINED**.

## Sources

Projects, read at these revisions:

- Firecracker `4c43556`: [host setup](https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md),
  [snapshots](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/snapshot-support.md),
  [specification](https://github.com/firecracker-microvm/firecracker/blob/main/SPECIFICATION.md),
  [device passthrough](https://github.com/firecracker-microvm/firecracker/blob/main/docs/device-passthrough.md)
- Cloud Hypervisor `bca5d2d`: [README](https://github.com/cloud-hypervisor/cloud-hypervisor/blob/main/README.md)
- Apple container `bdd226e`: [technical overview](https://github.com/apple/container/blob/main/docs/technical-overview.md)

Vendor pages, seen only as search summaries:

- [Mac mini](https://www.apple.com/mac-mini/specs/), [Mac Studio](https://support.apple.com/en-us/128107)
- [DGX Spark](https://docs.nvidia.com/dgx/dgx-spark/hardware.html),
  [RTX PRO 6000](https://www.nvidia.com/en-us/products/workstations/professional-desktop-gpus/rtx-pro-6000-family/)
- Nested virtualization on Apple silicon: [Hypervisor updates](https://developer.apple.com/documentation/updates/hypervisor),
  [UTM issue 6700](https://github.com/utmapp/UTM/issues/6700)

## Native inference evidence

The optional [native inference packet](inference.py) supplements the existing
isolation packet. It keeps both the earlier isolation judgement and the exact
build, input set, runtime image, dependency lock, host kernel, execution kernel,
CPU features, firmware and accelerator driver in scope. It records 30 paired
cold/warm runs, output token counts and peak host, accelerator and runtime
buffer memory for one exact context, batch and concurrency cell. The reported
warm token rate is end to end. Declare deadlines, capacities and reserves before measurement. A cell cannot
pass if it exhausts capacity, records any failed run, or uses another device.
The reviewer must be independent of the measurer and review the exact log.

| Profile | Native inference evidence considered | Current status |
| --- | --- | --- |
| Dedicated Linux machine | CPU or an explicitly reviewed CUDA device with exact driver and device identity. A unified CUDA host declares its physical pool and device quota. | `NO_DECISION` |
| Bare-metal Linux KVM guest | CPU using its own execution kernel and approved image | `NO_DECISION` |
| Linux guest on a separate Mac | CPU using the recorded guest image | `NO_DECISION` |
| Dedicated arm64 Mac | A Metal profile requires an independently reviewed whole-machine isolation packet, matching kernel and firmware, and one shared memory limit. | `NO_DECISION` |

GPU passthrough remains outside these reviewed guest profiles. A dedicated GPU
packet does not admit a shared GPU server or authorize exposing a GPU to a worker.

```bash
PYTHONPATH=src python3 docs/infra/isolation/inference.py template > inference.json
PYTHONPATH=src python3 docs/infra/isolation/inference.py inference.json isolation.json --at 2030-01-31T00:00:00Z
python3 tools/run_tests.py test_isolation_inference test_isolation_qualification
```

For unified memory, report mutually exclusive CPU and device resident bytes
sampled at the same instant for each run. Each pair should be taken at the peak
combined residency. The accelerator also has its own quota after its reserve.
Runtime buffers are a subset of residency and are checked against their own
predeclared budget. Measure separate physical pools independently on a
discrete device. Use a fresh process for cold samples and the same loaded
process for warm samples. Count completion tokens under the pinned template
and report failed samples alongside the measurements.

The command reads two local files and starts no work. Keep raw logs with the
reviewer. An eligible report can go to the owners of the original isolation
decision and the [capacity plan](https://github.com/FZKML/model/issues/161).
Synthetic input produces rehearsal evidence only. A change to the host,
components, device, model, workload, or review invalidates the relevant result.
If a future authorized trial exceeds a declared limit, stop admission and revert
that route under the existing host rollback procedure above.

Before any physical trial, the owners must name one device and host boundary,
one scoped operator, one independent reviewer and one locked runtime/checkpoint
pair. Approve access, isolation and egress evidence, the synthetic workload
and its limits, an exact start and expiry, a cost ceiling and stop authority.
Record the maximum approved RAM, VRAM and buffer bytes, context, batch,
concurrency and wall time in the decision. Revoke the scope and retain
unconfirmed holds through rollback. Qualification needs independent review of
the exact measurements and grants no serving authority on its own.
