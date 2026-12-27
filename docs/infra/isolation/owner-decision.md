# Owner decision: where hostile jobs may run (#22)

**Decided: nothing yet.** Written by an engineering session. The recommendation is advice, not a review.

## Why this needs you

Every parser, build and test in this repository runs on a mock. To run real ones, hostile bytes need a machine
that can be lost without harm. Choosing, paying for and connecting it is yours alone.

**It blocks:** real parsing (#12), real workers (#21), real test evidence for repairs (#23).
**It does not block:** the broker, contracts, reviews, or inference on your Mac.

## The question

**Which machine should we measure first?**

| | A. Separate Linux server | B. Second Mac | C. Machine erased after each job |
|---|---|---|---|
| Isolation | One KVM microVM per job | One Linux guest per job | Whole machine per job |
| Good | Small, open and well-documented boundary. Fast reset | Quiet, simple to own. Runs arm64 Linux | Strongest separation from other jobs |
| Bad | You have to run a Linux server | Closed-source boundary, fewer public tests. No x86-64 speed | Slow reset. A job can reach the firmware |
| Name in the results | `kvm_microvm_bare_metal` | `guest_on_separate_mac` | `physical_machine_reimaged` |

**Recommended: A**, as a trial with no commitment. It has the best-documented boundary, and the backend can be
built on published interfaces. B is the fallback if all jobs are arm64 Linux.

**Not possible:** the Mac that holds your keys, a plain container, or a GPU server that holds models. Each
fails a required guarantee ([comparison](README.md#isolation-candidates)).

**You may also decide to wait.** Then everything stays on mocks and nothing breaks.

## What a trial machine needs

Estimated from the worker profiles of #21, not measured. One heavy job at a time.

| | At least | Why |
|---|---|---|
| Type | Bare metal, x86-64 with KVM. No virtual server | A guest inside a guest is a different, less tested boundary |
| Memory | 64 GB | Largest profile is 32 GiB, plus host and VMM |
| Processor | 8 cores | `compilation` and `testing` may use 8, with SMT off |
| Disk | 500 GB SSD that may be erased | 32 GiB scratch per job, images and room for resets |
| Network | Its own segment. Management from your side only | A guest gets no network. The host must not reach your keys either |

Prices were not collected. Renting by the hour is enough for a trial if the provider gives bare metal, lets you
cut the power, and lets you erase it. Do not reuse a machine that has held credentials.

## What to answer

1. A, B, C or wait.
2. A spending limit and an end date for the trial.
3. Who runs the measurements, and **who else judges them**. It must not be the same person.
4. May stage 4, the flood and escape tests, run on that machine? Your provider's terms must allow it.

## What happens then

| Step | Who |
|---|---|
| Machine set up, holding nothing of value | You |
| Backend for the runner written and reviewed, still switched off | Engineering session, then a reviewer |
| [Stages 1 to 4](qualification.md) measured | The person you named |
| Results judged | The other person |
| Containment decision for exact revisions | Independent reviewer |
| Real backend allowed in the code | Separate pull request, after all of the above |

If any step fails, stop and go back to mocks: [rollback](README.md#rollback). The trial machine is erased and
nothing else changes.
