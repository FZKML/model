# Measurement plan (#22)

Version 3.0.0. Before anything was measured, version 2 added a limit for erasing a physical machine and the
number of runs per check. Version 3, also before any measurement, added that all stages run on one unchanged machine,
that evidence is void 90 days after the first stage began, that the judge has no interest in the result, and
that every input is named by digest. A machine without guests no longer has to name a hypervisor. No limit was loosened. Commands: [qualification](qualification.md).

Fixed before anything is measured, so results cannot choose the rules. **Nothing here has been run.** It
needs a host, a reviewed backend for #21 and approval. Change this plan only with a new version and a reason.

## Compared

`kvm_microvm_bare_metal`, `guest_on_separate_mac` and `physical_machine_reimaged`, each with the same
workloads. A container inside the guest is measured only as an added layer. All inputs are synthetic.

## Workloads

| Profile (#21) | Synthetic job |
|---|---|
| `document_parsing` | 100 generated archives and texts, 10 of them malformed |
| `compilation` | Build a generated source tree, no dependencies fetched |
| `testing` | 1,000 generated tests, one of which hangs |
| `proof_checking` | One generated proof with a known answer, one wrong proof |
| `emulation` | Boot a minimal guest under TCG to a fixed serial message |

Same image digest, input digests and limits everywhere. An arm64 host and an x86-64 host run different images,
so compare their isolation, not their speed.

## Measures

30 runs per workload after 3 that are thrown away. Report count, median, p95 and every failure. Record host,
firmware, kernel, VMM, image and profile revisions.

| Measure | How | Limit declared now |
|---|---|---|
| Cold start | Request until the worker is verified | p95 ≤ 5 s for a guest, ≤ 30 min for a physical machine |
| Teardown | Kill until nothing is left | p95 ≤ 5 s for a guest, ≤ 30 min for a physical machine |
| Peak memory | From the host, guest plus VMM | Within the profile |
| Overhead | Same job on the bare host | ≤ 25% of wall time |
| Operator time | Minutes per week, written down | ≤ 60 |

The limits are proposals. Firecracker publishes at most 125 ms for boot with a minimal guest and at most
5 MiB of VMM memory. That excludes our image, disks and verification, so it is not used as our result.

## Reset and containment

Each must hold in **every** run. One failure means the guarantee is "no" and the candidate is out.

1. A marker written to disk, memory and every writable device is absent in the next run, after a normal end,
   a kill, and a power cut to the host.
2. Two runs never start with the same random seed or machine identity.
3. Input cannot be changed from inside. The guest reaches no network, metadata service, host socket, shared folder or device.
4. Fork, memory, disk and output floods and endless loops stop at the limit, and a neighbour's p95 changes by less than 10%.
5. The host has no credential of the trusted host, a repository or a cloud account.
6. Known escape tests for the VMM version fail. Passing this shows only that these tests failed.

## Excluded, and what that hides

Hardware side channels, malicious firmware from the factory, physical access, and unknown VMM faults are not
tested. The decision must accept them in writing or choose a physical machine.

## Result

Someone who did not run it judges the raw results (#24, #6). [`qualify.py`](qualify.py) applies the limits. Missing or
contradictory data gives `NO_DECISION`. Results go into `candidates.json` with basis `measured`.
