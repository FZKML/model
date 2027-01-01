# Disposable worker (#21)

**Status** Proposed. Not threat-reviewed by an independent person. **Execution is disabled:** the runner
accepts only a mock backend, and nothing here shows that a real worker contains anything.

A worker runs one command over exact inputs and then ceases to exist. Parsers, builds, tests, proof
checkers and emulators go there, so that hostile input never meets the host that holds keys, policy or
models.

Code: [`src/worker/`](../../src/worker/). Schemas: [`schemas/worker/`](../../schemas/worker/). Profiles:
[`profiles.json`](profiles.json).

## What a worker gets

| It gets | It never gets |
|---|---|
| One image, named by digest and signed by a governance image signer | A tag, or an image signed by anyone else |
| Named immutable byte inputs, checked by digest before staging and compared with staged bytes before and after the mock run | Writable input, or any other host path |
| Empty `/scratch` and `/output`, deleted afterwards | Space left over from an earlier run |
| `HOME`, `LANG`, `PATH`, `TMPDIR` with fixed values | Host variables, credentials, tokens, keys |
| One named command from its profile | A command line written by an agent |
| Limits on CPU, memory, processes, open files, disk, output and time | Network, devices, host sockets, KVM, privilege |

A job record has no field for anything in the right-hand column, so it cannot be asked for.

## Profiles

Ceilings, not sizes: a job asks for what it needs. **These numbers are estimates and have not been
measured.** #22 describes how to measure them.

| Profile | CPUs | CPU s | Memory GiB | PIDs | Scratch GiB | Output MiB | Wall s |
|---|---|---|---|---|---|---|---|
| `document_parsing` | 1 | 60 | 0.5 | 8 | 0.25 | 1 | 120 |
| `compilation` | 8 | 7200 | 16 | 512 | 32 | 64 | 1800 |
| `testing` | 8 | 7200 | 16 | 512 | 32 | 16 | 1800 |
| `proof_checking` | 4 | 7200 | 32 | 64 | 8 | 4 | 1800 |
| `emulation` | 4 | 3600 | 8 | 128 | 16 | 16 | 1200 |

Every profile requires at least a `microvm` boundary for real input. Emulation uses software emulation,
because KVM inside a guest would widen the attack surface. A run may take at most what is left of its
lease, which is 30 minutes at the longest.

The compilation profile supports the fixed IDs `build`, `format_check` and `lint`. The testing profile uses
`test`. The synthetic backend uses these IDs to report recorded outcomes for Rust and Python inputs.
Each approved decision binds the sealed job, including the requested command and input digests.

## Lifecycle

1. **Plan.** Check the image signature, the job and the exact inputs. Derive complete settings. Exchange
   the broker's decision (#20), which names this job's digest and works once. One runner per store.
2. **Start and verify.** The backend starts an idle worker and reports its identity and real settings. An
   identity used before, or any difference in the settings, ends the run before the command starts.
3. **Run.** The backend calls `step` often, at least every 120 seconds. If the lease, agent, policy epoch or system is no longer in
   force, the image is revoked or our clock says time is up, the command is killed. The backend works on
   copies, and its error codes are not recorded.
4. **Collect.** Read only declared files: plain, unlinked elsewhere, within their size. A file with a
   declared kind must be a valid record of that kind. One surprise refuses the whole run.
5. **Destroy.** Stop everything, count what is left, delete the workspace. Output is returned only if the
   count is zero processes, mounts, devices and disks. The count is recorded as `residue`.
6. **Hand back.** Tell the broker that the run is over and what it used. Only then may another agent write to
   the same paths. After a failed teardown this waits for `recover`.

| State | Meaning |
|---|---|
| `STARTING` | Decision spent, worker not verified yet |
| `RUNNING` | Settings verified, command started |
| `SUCCEEDED` | Command ended with 0, output accepted, workspace gone |
| `REFUSED` | Stopped before the command started |
| `FAILED` | Command, output check or teardown failed |
| `CANCELLED` | Lease ended, agent revoked, epoch advanced or system stopped |
| `TIMED_OUT` | Past its wall time or its lease |
| `LIMIT_EXCEEDED` | Used more than a limit |
| `INTERRUPTED` | The runner itself stopped |

**Killed at any point.** `test_recovery_after_a_kill_at_every_step` ends a real process before and after each
lasting step, 20 places in all. Each time a new runner cleans up, nothing of the old run is returned and the
next run succeeds and its paths are free. `recover` also hands back a decision that was spent and never became a
run: the first record is written before a worker starts, so without one nothing ran.
`test_recovery_that_is_killed_as_well` kills the recovery itself in the same way.

A failed teardown, or a run without an ending, blocks the runner until `recover` has destroyed what is
left. The backend must confirm it, even if the directory is already gone. A test that fails is a result: the command must report it in its output and still end with 0.

## What a backend must do

Implement `start`, `run` and `destroy` in [`runner.py`](../../src/worker/runner.py). In addition:

- Apply every setting from outside the guest. A report from inside the guest is not evidence.
- Build `/input` as a read-only image or device. File permissions, as the mock uses, are not enough.
- Enforce limits while running. Checking afterwards only catches a backend that failed to.
- Give each run a fresh guest and never resume a snapshot that has seen input.
- `start` must give each worker a new random identity of 32 hexadecimal characters.
- `destroy` must be safe to repeat and count from outside the guest. If it cannot count, it must raise.

## Threats and tests

| Threat | Control | Test |
|---|---|---|
| Substituted image | Signed digest, checked again at start | `test_image_identity`, `test_started_worker_must_match` |
| Input changes the source | Read-only input, compared after the run | `test_modified_input` |
| Data leaves, or instructions arrive, by network | No network, checked at start | `test_refused_at_startup_never_runs` |
| Credentials from the host | Fixed variable list, no sockets | `test_started_worker_must_match` |
| Link or pipe in the output | Opened without following links; one link only | `test_unexpected_output` |
| Output flood | File count and size limits before reading | `test_unexpected_output` |
| Residue reaches the next run | Fresh workspace, blocked runner | `test_killed_process_leaves_nothing_reusable` |
| Agent widens its job | Job digest bound to the broker's decision | `test_decision_is_for_this_job_and_used_once` |
| A used worker is used again | Identity never seen before | `test_a_used_worker_is_refused_even_after_a_failure` |
| Work goes on after its permission ended | Broker asked at each step, paths closed until teardown | `test_a_failed_teardown_keeps_the_paths_closed` |
| Escape from the guest | **None here.** Needs a real boundary | Not tested |

## Before real input is allowed

All of these, each accepted by someone who did not build it:

- [ ] A boundary chosen with measurements (#22)
- [ ] A backend that enforces and observes the settings from outside the guest
- [ ] Escape, network, fork, memory, disk and output-flood tests against that backend
- [ ] Reset verified after normal end, kill and host crash
- [ ] Asymmetric image signatures and protected keys in place of the synthetic HMAC keys of #5
- [ ] An incident drill with a worker treated as compromised
- [ ] A containment decision naming exact host, hypervisor, image and profile revisions

Any change to those revisions voids the decision.

`check_host` in [`containment.py`](../../src/worker/containment.py) checks that a host is still the one that was
measured: six components by digest (firmware, kernel, hypervisor, VMM, backend, guest image), the profile and the
raw measurements. **It approves nothing and nothing calls it.** Two parts are missing on purpose. A review of the
host by someone who built none of it needs its own action in the authority matrix of #5. And the runner refuses
every real backend: changing that is a separate, reviewed change.
