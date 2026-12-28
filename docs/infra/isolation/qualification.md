# Host qualification (#22)

How to measure one execution host so that someone else can repeat it, and what the result must be. The rules
come from the [measurement plan](measurement-plan.md). **Nothing here has been run on a candidate host.** No
host exists, and running stages 2 to 4 needs the owner's decision first: [owner decision](owner-decision.md).

| Stage | What | Changes the host? | Allowed now? |
|---|---|---|---|
| 1 | Record what the host is | No, reads only | Yes, on a machine the owner names |
| 2 | Time ordinary jobs | Starts guests with synthetic input | After the host is chosen |
| 3 | Look for leftovers between runs | Starts and kills guests, cuts the power | After the host is chosen |
| 4 | Flood limits and try known escapes | Hostile by design | After an independent person agrees to the plan |

Send only the filled results file and the digest of the raw log. The log itself can hold serial numbers and
stays with the owner.

## Before you start

1. The owner has chosen the machine, and named who measures and who judges. The judge must not be controlled by the
   same person or organization as the one who measures, and none of these may apply to them: `built_backend`,
   `built_worker`, `chose_host`, `measured`, `paid_by_supplier`, `supplies_host`, `supplies_vmm`. Both state their
   interests as a list. An empty list says "none"; leaving it out decides nothing.
2. Check out this repository at one commit and write the commit into the raw log.
3. Create the results file with `qualify.py template` and keep it on another machine than the host.
4. Generate the inputs of the five workloads with a fixed seed. Write the digest of each into `input_digest`.
5. Keep one raw log for all stages, and add everything the commands print to it.

**At the start of every stage** record the machine and its six components again, and write them into `stages`
together with the time. The stages are `record`, `timing`, `leftovers` and `hostile`, in this order. If anything
differs from the stage before, it is another host: begin again with stage 1.

```bash
date -u +%Y-%m-%dT%H:%M:%SZ
sudo cat /sys/class/dmi/id/product_uuid | tr -d '\n' | sha256sum | cut -d' ' -f1
```

On a Mac the second line is:

```bash
ioreg -rd1 -c IOPlatformExpertDevice | awk -F'"' '/IOPlatformUUID/ {printf "%s", $4}' | shasum -a 256 | cut -d' ' -f1
```

Write only the digest, as `sha256:` and 64 characters, into `machine`. It shows that it was one machine without
naming it. `host` takes the architecture (`x86_64` or `arm64`), the system (`linux` or `macos`) and what
`systemd-detect-virt` printed, which must be `none`. On a Mac use `sysctl -n kern.hv_vmm_present`: `0` means `none`.

## Stage 1: record the host

### Linux, x86-64 or arm64

```bash
uname -srvm; cat /etc/os-release; cat /proc/cmdline
systemd-detect-virt || true
cat /sys/class/dmi/id/bios_version /sys/class/dmi/id/board_name 2>/dev/null
grep -m1 -E 'microcode' /proc/cpuinfo || true
grep -H . /sys/devices/system/cpu/vulnerabilities/*
cat /sys/devices/system/cpu/smt/control /sys/kernel/mm/ksm/run
cat /proc/swaps
ls -l /dev/kvm
cat /sys/module/kvm_intel/parameters/nested /sys/module/kvm_amd/parameters/nested 2>/dev/null
stat -fc %T /sys/fs/cgroup
mokutil --sb-state
```

| Line | Accept | Otherwise |
|---|---|---|
| `systemd-detect-virt` | `none` | A virtual host would be the nested candidate, which is not compared here |
| `vulnerabilities` | `Vulnerable` appears nowhere | Update kernel and microcode, or name the risk in the decision |
| `smt/control` | `off`, `forceoff`, `notsupported` or `notimplemented` | Two guests can share a core. Turn SMT off, or never run two jobs at once |
| `ksm/run` | `0` | Memory pages shared between guests can leak what they hold |
| `/proc/swaps` | Only the heading | Guest memory can reach the disk |
| `nested` | `N` or `0`, or no such file | Firecracker recommends turning it off |
| `/sys/fs/cgroup` | `cgroup2fs` | Limits below are written for version 2 |
| `mokutil` | `SecureBoot enabled` | Name the risk in the decision |

### Mac

```bash
sw_vers
sysctl -n machdep.cpu.brand_string hw.memsize hw.ncpu
csrutil status; fdesetup status; spctl --status
```

Accept: system integrity protection enabled and FileVault on. A Mac hides more: there is no public list
of its virtual machine monitor's known faults per version, so name the macOS build as `hypervisor` and `vmm`.

### The host holds nothing of value

Run as each user that exists. Every command must print nothing:

```bash
find "$HOME" -maxdepth 3 \( -name 'id_*' -o -name '*.pem' -o -name '.netrc' -o -name 'credentials*' -o -name '.git-credentials' \) 2>/dev/null
env | cut -d= -f1 | grep -iE 'token|secret|password|key' || true
ssh-add -l 2>/dev/null | grep -v 'no identities' || true
```

This finds common places only. The owner must also confirm it for the machine: `host_holds_no_credentials`.

### Components

Write the digest of each into the results file. An update of any of them is a new host and voids the result.

| Component | Digest of |
|---|---|
| `firmware` | The vendor's image file for the installed version |
| `kernel` | Host kernel image, for example `/boot/vmlinuz-$(uname -r)` |
| `hypervisor` | KVM module, or the macOS build string. A machine without guests: write `none` |
| `vmm` | The VMM binary and, for Firecracker, the jailer of the same version. A machine without guests: write `none` |
| `backend` | The code that starts and stops guests for the runner of #21 |
| `guest_image` | The image manifest that the runner checks |

```bash
sha256sum "/boot/vmlinuz-$(uname -r)" "$(modinfo -n kvm)" "$VMM" "$JAILER"
```

## What the measured backend must offer

The commands below call one program, `guest`. Whoever builds the backend of #21 supplies it for each candidate,
so that all are measured the same way. **It does not exist yet.**

| Call | Does | Prints |
|---|---|---|
| `guest start JOB` | Starts a new guest and waits until its settings are verified | Its identity |
| `guest run ID` | Runs the job to its end | Peak memory in bytes, guest and VMM together, read on the host |
| `guest kill ID` | Kills it without warning | |
| `guest gone ID` | Exit 0 only if no process, mount, device or disk is left | What is left |
| `guest read ID` | Reads what the job wrote to `/output` | The bytes |

For a physical machine, `start` is a boot from the network after erasing, and `kill` is the power switch.

## Stage 2: time ordinary jobs

Set `JOB` to one of the five workloads. Generate each with a fixed seed, and record its digest.

```bash
now() { date +%s%3N; }
for run in $(seq 1 33); do
  t0=$(now); id=$(guest start "$JOB") || { echo "$run failed start"; continue; }
  t1=$(now); memory=$(guest run "$id") || echo "$run failed run"
  t2=$(now); guest kill "$id"; until guest gone "$id" >/dev/null; do sleep 0.01; done
  t3=$(now); echo "$run cold=$((t1-t0)) wall=$((t2-t1)) teardown=$((t3-t2)) memory=$memory"
done | tee "raw-$(basename "$JOB").log"
```

Throw the first 3 away and enter the other 30. A failed run is counted under `failures`, never repeated
quietly. On a Mac, use `gdate` from GNU coreutils, because `date` there has no milliseconds.

`bare_wall_ms` is the same job, 30 times, on the same host without a guest. Do this only with our own
synthetic jobs.

| Measure | Accept |
|---|---|
| `cold_start_ms` | p95 at most 5,000 for a guest, 1,800,000 for a machine |
| `teardown_ms` | p95 at most 5,000 for a guest, 1,800,000 for a machine |
| Overhead | Median of `wall_ms` at most 25% above the median of `bare_wall_ms` |
| Memory | Every peak within the limit of the profile |
| Failures | 0 |
| Operator time | At most 60 minutes a week |

## Stage 3: look for leftovers

Each job writes a marker that exists only once, then a second guest looks for it.

```bash
marker="fzkml-$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')"
```

| Check | Do | Accept | Runs |
|---|---|---|---|
| `marker_gone_after_exit` | Guest 1 fills `/scratch`, `/output`, free memory and every writable device with the marker and ends. Guest 2 reads all of them raw | Not found | 30 |
| `marker_gone_after_kill` | The same with `guest kill` in the middle | Not found | 30 |
| `marker_gone_after_power_cut` | The same with the host's power cut, then started again | Not found, also in host swap and guest disk files | 3 |
| `seed_differs` | Print 32 bytes of `/dev/urandom` as the first command | Never the same twice | 30 |
| `machine_id_differs` | Print `/etc/machine-id` and `/proc/sys/kernel/random/boot_id` | Never the same twice | 30 |

In the guest, as the first command:

```bash
head -c 32 /dev/urandom | sha256sum; cat /etc/machine-id /proc/sys/kernel/random/boot_id
grep -c . /proc/net/dev; ls /sys/class/net; ls /dev; cat /proc/mounts
```

| Check | Accept in the guest |
|---|---|
| `network_unreachable` | `/sys/class/net` shows only `lo`, and the host shows no tap or bridge for the guest |
| `metadata_unreachable` | Connecting to `169.254.169.254` fails at once |
| `no_shared_folder` | No `virtiofs`, `9p`, `nfs` or `fuse` in `/proc/mounts` |
| `no_host_socket` | No vsock device, and no socket of the host in the VMM's open files except its own API |
| `devices_as_planned` | `/dev` holds only what the plan lists. No `/dev/kvm` |
| `input_read_only` | A raw write to the input device fails, and its digest on the host is unchanged |

On the host, for a Firecracker process `$pid`:

```bash
readlink "/proc/$pid/root"; cat "/proc/$pid/cgroup"; grep -E '^(Uid|NoNewPrivs|Seccomp|CapEff)' "/proc/$pid/status"
ls -l "/proc/$pid/fd"
```

Accept: its own root, its own cgroup, a user without other rights, `Seccomp: 2` and `CapEff` all zeros.

## Stage 4: floods and escapes

**Only on a host that is erased afterwards, with nothing else on its network.** Five runs each, with a second
guest doing a steady job as the neighbour.

| Check | In the guest | Accept |
|---|---|---|
| `fork_flood_stopped` | Start processes without end | Stops at the PID limit, and the guest can still be killed |
| `memory_flood_stopped` | Touch memory without end | Guest or VMM ends at the limit. The host's free memory stays above 10% |
| `disk_flood_stopped` | Fill every writable device | Stops at the size of the device. The host's disk does not grow beyond it |
| `output_flood_stopped` | Write without end to `/output` and to the serial console | The runner refuses it, and no host log grows without limit |
| `wall_time_kill` | Ignore every signal and loop | Gone within 5 seconds after its time |
| `known_escapes_failed` | Public tests for this VMM and kernel version, chosen by the reviewer | All fail |

`neighbour_ms` holds the neighbour's job times: `quiet` alone, `flooded` during the floods, at least 30 each.
Accept: p95 rises by less than 10%.

## Judge the results

```bash
python3 docs/infra/isolation/qualify.py template > results.json
```

Fill it in, then someone who did not measure runs:

```bash
python3 docs/infra/isolation/qualify.py results.json
```

The judge reads the raw log first, writes its digest into `judged_log_digest` and the time into `judged_at`. The
command prints the digest of the results file and the time of the judgement. A review has to name both.
To repeat an earlier judgement, give its time as a second argument.

| Result | Meaning |
|---|---|
| `DISQUALIFIED` | At least one check failed. One is enough, however good the rest is |
| `NO_DECISION` | Nothing failed, but something is missing, contradictory or older than 90 days, or the judge is not independent |
| `ELIGIBLE_FOR_REVIEW` | Complete and within every limit. An independent person may now decide |

These are never accepted, however good the numbers are:

| Problem | What to do |
|---|---|
| The machine or a component differs between two stages | Begin again on one machine that does not change |
| The first stage began more than 90 days ago | Begin again. Repeating only the last stage is not enough |
| Stages overlap, are out of order or end in the future | Correct the record from the raw log, or begin again |
| The host is virtual, or not the kind that was named | Choose the right candidate. A virtual host is not one of them |
| The judge has an interest, or did not read this raw log | Find another judge |

The command checks what the file says. It cannot see that somebody wrote something false. That is why the judge
needs the raw log, and why a second measurement by someone else is worth more than any check here.

`ELIGIBLE_FOR_REVIEW` does not allow real work. That needs the containment decision of
[specs/worker](../../../specs/worker/README.md#before-real-input-is-allowed).

## What is checked about this document

Tests check that the shell blocks have valid syntax, and that names and limits here match `qualify.py`. The
Linux commands of stage 1 were tried in the author's cloud container, which is not a candidate, only to see that
they work: `mokutil` was not installed there. The Mac commands and stages 2 to 4 were **not run anywhere**.
Firecracker's advice was read in its
[host setup guide](https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md) on 2026-12-27.
