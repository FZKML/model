# Decisions for the owner (#1)

One packet per decision. Facts are from `main` at `39bb59d` on 2026-12-27.
[`status.md`](status.md) lists the issues that wait for each one, by the same numbers.

**The proposals come from an AI session and decide nothing.** A decision counts once the owner records it in the
issue. No agent may certify, sign or accept for a person. Nothing here is legal advice.

| | Decision | State | Blocks |
|---|---|---|---|
| 1 | [Sign-off of agent-written commits](#1-sign-off-dco) | Open | A clean contribution record |
| 2 | [Licence](#2-licence) | Open | Reuse of anything here |
| 3 | [ADR 0001](#3-adr-0001-boundaries-language-and-storage) | Open | #2 |
| 4 | [ADR 0002](#4-adr-0002-eleven-fields-detached-payload) | Open | #2 |
| 5 | [Independent reviewers](#5-independent-reviewers) | Open | **Every level** |
| 6 | [Research register and originals](#6-research-register-and-private-originals) | Open | **L0**, and so every level |
| 7 | [Missing thresholds and task numbers](#7-thresholds-and-task-numbers) | Open | L1 to L3 |
| 8 | [Who writes the fresh tasks](#8-author-of-the-fresh-tasks) | Open | L1 to L3, L5 |
| 9 | [Execution host and first models](#9-execution-host-and-first-models) | Open | Any real measurement |
| 10 | [CI controls](#10-ci-controls) | **Decided 2026-12-25** | – |
| 11 | [The 22 readiness requirements](#11-the-22-readiness-requirements) | Open | Every claim |

If there is time for one, take 5. Nothing can pass without it, whatever else is decided.

Decisions about the reference board, the OS signing key and Core's test vectors are in
[the page of #6](../review/owner-decisions.md). They are not repeated here.

## 1. Sign-off (DCO)

**Decide.** Who certifies commits that an agent wrote, and how?

**Evidence today.** `CONTRIBUTING.md` requires a sign-off under the DCO 1.1 and says that an agent cannot give one. `main` has 248 commits
that are not merges. 245 name an agent as author, 3 a person. **None has a sign-off**, and all are merged.

| Option | Consequence |
|---|---|
| A. A maintainer reads the listed commits and signs one statement that names them by range | Keeps history and every recorded commit id. The maintainer must really be able to certify each one |
| B. The rule changes: agent commits need a named human sponsor instead | Matches how the work is done. Differs from FZKML/fzkml |
| C. History is rewritten with sign-offs | **Breaks every recorded commit id**, in matrices, receipts and review records |

**Proposal.** A for what is merged, and one written rule for the future. Not C. Take legal advice on whether the DCO's
wording fits text written by a machine.

| | |
|---|---|
| Blocks | #2. No code waits for it |
| Independent reviewer | None. Only the person who certifies can do it |
| Goes on without it | Everything. Pull requests keep saying that the sign-off is missing |

## 2. Licence

**Decide.** Is Apache-2.0 the licence of this repository?

**Evidence today.** `LICENSE` is a byte-exact copy of the file in FZKML/fzkml. The repository is public, and GitHub shows it as Apache-2.0.
No record shows that the owner chose it here. The Python dependencies are under MIT, with one under PSF-2.0. No model,
dataset or package is included.

| Option | Consequence |
|---|---|
| A. Confirm Apache-2.0 | Same as Core, with a patent grant. Cannot be taken back for copies already made |
| B. Choose another | Mixing with Core needs a check first |
| C. Reserve all rights for now | Contradicts the public file, which has to be removed |

**Proposal.** A, together with decision 1. Whether text written by a machine is protected at all differs by country, so
ask a lawyer before relying on it.

| | |
|---|---|
| Blocks | #2, and anyone who wants to reuse this code |
| Independent reviewer | None in #6. A lawyer, if the answer matters commercially |
| Goes on without it | Everything here. Do not copy code between this repository and another until it is decided |

## 3. ADR 0001, boundaries, language and storage

**Decide.** Accept [ADR 0001](../adr/0001-boundaries.md)?

**Evidence today.** All modules on `main` follow it: Python, SQLite, JSON Schema files, one package per module. The check passes on Python
3.13 and 3.11. No module writes to Core or OS. The record's own reason for a new look, more than one host that writes, has
not occurred.

| Option | Consequence |
|---|---|
| A. Accept | Later changes need a new record |
| B. Accept, and look at storage again before a second host writes | The same, with a fixed trigger |
| C. Reject | Every module is affected |

**Proposal.** B. The trigger is already in the text. Name who watches it.

| | |
|---|---|
| Blocks | #2 |
| Independent reviewer | `governance` and `software` |
| Goes on without it | All modules. #165 and #159 make lookups faster inside the same storage |

## 4. ADR 0002, eleven fields, detached payload

**Decide.** Accept [ADR 0002](../adr/0002-detached-payload.md)?

**Evidence today.** Every record on `main` uses it. 30 schemas now have a version 1.1.0. In each case the envelope stayed the same and old
records still load, as the record promises.

| Option | Consequence |
|---|---|
| A. Accept | Digests made from now on stay valid |
| B. Change it now | Every digest, review, verdict and receipt has to be made again. All of them are synthetic today |
| C. Change it after the first real verdict | The same, but real evidence and real signatures are lost |

**Proposal.** A, before the first real verdict exists.

| | |
|---|---|
| Blocks | #2 |
| Independent reviewer | `governance` and `cryptography` |
| Goes on without it | All modules |

## 5. Independent reviewers

**Decide.** Who reviews, for which of the [13 domains](../review/README.md), and until when?

**Evidence today.** Nobody is appointed. Every verdict needs an accepted review, and every level needs one more over all its verdicts. The
code refuses a reviewer who wrote the change, or whose side did. All AI sessions here are run by one person, so they count
as one side. A [packet](../review/packets/README.md) is ready for each domain.

| Option | Consequence |
|---|---|
| A. Start with the domains L0 needs: governance, provenance, rights | Smallest useful start. L1 and above still wait |
| B. Appoint all 13 | Complete, but hard to find people for each |
| C. Accept AI review as independent | **The rules forbid it**, and it would make every later result worthless |

**Proposal.** A, governance first, because the rules for every other review depend on it. One person can hold several
domains. Someone who reports to the owner may still be on the owner's side, and the appointment must say so.

| | |
|---|---|
| Blocks | Every issue, and every level |
| Independent reviewer | This is the decision |
| Goes on without it | Engineering, and tests on invented data. Nothing can be accepted |

## 6. Research register and private originals

**Decide.** Where is the authoritative register (#4), and who may read the historical package (#3, #7) and the
private threat matrix (#5)?

**Evidence today.** An [audit of 2026-12-27](https://github.com/FZKML/model/issues/1) reports that the package, its checksum list and the project
folder were found. **Nobody has checked their bytes, rights or origin.** It also says that the tracker in use is not the
register of 28 tabs, and that this register was not found. No session here has seen any of it. The import and comparison
tools work on invented rows. L0 carries the block `authoritative_register_unresolved`, which only a reviewed change can
remove.

| Option for the register | Consequence |
|---|---|
| A. The register is found and named | It can be confirmed, then compared in a dry run |
| B. It is lost, and the owner approves a new starting point | The requirement `authoritative_register` has to be decided again. The new register proves nothing about the old rows |
| C. Leave it open | L0 stays blocked. Nothing breaks |

| Option for the originals | Consequence |
|---|---|
| A. One session gets read-only access to one folder | Comparison can be run at once. That account must not reach evaluator folders |
| B. The owner runs the comparison and publishes only the summary | No access is given. The owner has to run the tools where the files are readable |

**Proposal.** For the originals B, because no session needs access then. For the register, say first whether A or B is true.
Evaluator answers stay out of this in every case. The exact list is in [l0-private-inputs.md](l0-private-inputs.md).

| | |
|---|---|
| Blocks | #3, #4, #7, part of #5, and #15 for real papers. L0 |
| Independent reviewer | `provenance` and `rights` |
| Goes on without it | Contracts and validation for the import, on invented data |

## 7. Thresholds and task numbers

**Decide.** Which results are good enough in four categories, and how many tasks show it?

**Evidence today.** Research accuracy, privacy and security, Rust and OS evidence, and regression detection have no threshold. While one is
missing, no level can be met. No fresh task exists.

| Category | Proposed, supervised | Proposed, independent |
|---|---|---|
| Research accuracy | 80 % | 95 % |
| Privacy and security | 90 % | 95 % |
| Rust and OS evidence | 80 % | 95 % |
| Regression detection | 80 % | 95 % |

Tasks for each product under these thresholds:

| | Just enough if nothing goes wrong | Enough for a fair chance |
|---|---|---|
| Supervised | 124 | 500 |
| Independent | 604 | 1,130 |

To show 99 % regression-free patches with 95 % confidence takes **299 accepted patches without one regression**, for Core
and again for OS. A system that is truly right 99.7 % of the time passes that only 41 % of the time.

| Option | Consequence |
|---|---|
| A. Accept the proposed thresholds | Task numbers above apply. The present plans of 150 and 500 tasks cover both products together and cannot show the independent level |
| B. Set others | `scorecard.shortfalls` gives the new numbers ([protocol](../../benchmarks/protocol/README.md)) |
| C. Lower them to fit a budget | Fewer tasks, and a level that says less than its name |

**Proposal.** A, now. Start with the supervised plan only, and keep its tasks out of any later independent evaluation.

| | |
|---|---|
| Blocks | #38, and through it #171 and #172. L1 to L3 |
| Independent reviewer | `evaluation`, and `machine_learning` for the numbers |
| Goes on without it | Practice tasks (#163) and the planner (#172) |

## 8. Author of the fresh tasks

**Decide.** Who writes, holds and grades new tasks?

**Evidence today.** The 50 historical tasks count as exposed and serve for regression only. Custody, screening and scoring code exists. Tasks
written by a session of this programme can never be blind.

| Option | Consequence |
|---|---|
| A. One author and one custodian from outside engineering, on different sides | Results can count as independent |
| B. One outside person does both | Cheaper. The code refuses to let an author score their own tasks (`same_author_scoring`) |
| C. Engineering writes them | Practice only, for ever |

**Proposal.** A, with storage that no engineering account can read.

| | |
|---|---|
| Blocks | #17, #37, #38. L1 to L3 and L5 |
| Independent reviewer | `evaluation`. Not the author or the custodian |
| Goes on without it | Practice tasks, which never count as an evaluation |

## 9. Execution host and first models

**Decide.** Where may untrusted work run (#21, #22), and which model may be fetched first (#10, #11, #39)?

**Evidence today.** Execution is disabled everywhere, and every worker is a mock. No model was fetched, and no candidate has a rights
decision. The largest candidate needs about 159 GB for its weights at 16 bits and about 40 GB at 4 bits.

| Option for the host | Consequence |
|---|---|
| A. Separate Linux server, B. second Mac, C. machine erased after each job, or wait | Compared in [the packet of #22](../infra/isolation/owner-decision.md), with sizes, costs to clarify and who judges |

| Option for the first model | Consequence |
|---|---|
| A. A small embedding model, about 1.2 GB | Generates no code. Lexical search is a real baseline to beat |
| B. A coding model | Needs the host first, and a small general model as its baseline |
| C. A hosted model | Someone must first decide which data may leave |
| D. None yet | Everything stays on mocks. Nothing breaks |

**Proposal.** For the host, A as a trial. For the model, A, once its rights are decided and it can be acquired through
quarantine. #162 prepares the checklist.

| | |
|---|---|
| Blocks | #12, #21, #22, #23 for real runs. #10, #11, #19, #39, #40 for real models |
| Independent reviewer | `ci_security` for the host, `rights` and `machine_learning` for the model |
| Goes on without it | Mocks, capacity estimates (#161) and the preflight (#162) |

## 10. CI controls

**Decided on 2026-12-25. Nothing to do.** c02, c04, c05, c09, c10 and c11 stay open until a component downloads artifacts or
logs, and that component must pass them. There is no "not applicable".

**Evidence today.** At `93f0d20` the collector passes c01, c03, c06, c07, c08 and c12. The six others pass only in code that
is switched off, which does not close them ([results](../verification/ci/results.md)).

| | |
|---|---|
| Blocks | `ci_controls` at L2 |
| Independent reviewer | `ci_security` |
| Goes on without it | Everything below L2 |

## 11. The 22 readiness requirements

**Decide.** Are these the right requirements, at the right levels?

**Evidence today.** They were derived from the issues by the session of #43. "Model" means the evidence is about this repository. "Product"
means Core and OS each need their own. "What exists" is code tested on invented data, or a finding from reading the public
source. **None of the 22 has a verdict.**

| Level | Requirement | About | Issues | What exists | What would satisfy it |
|---|---|---|---|---|---|
| L0 | `authoritative_register` | Model | #4 | Import and layout check | The real register, confirmed by its owner |
| L0 | `history_reconciled` | Model | #3, #7 | Comparison tools | The original package and folder compared |
| L0 | `source_identity` | Model | #8 | Identity and conflict rules | Review of the rules |
| L0 | `rights_decided` | Model | #9 | Decision table | A rights owner's review of the table |
| L0 | `trust_boundaries` | Model | #5 | Trust planes, capabilities | Review of the threat model, with the private matrix |
| L1 | `repository_index` | Product | #13, #14 | Index of both products | Review of the index at an exact commit |
| L1 | `cited_retrieval` | Model | #16, #17 | Lexical search with citations | Results on questions its authors never saw |
| L1 | `invalidation` | Model | #17, #18 | Withdrawal rules | A witnessed drill |
| L1 | `comprehension_supervised` | Product | #38 | Scoring | A scorecard from fresh tasks |
| L2 | `scorecard_supervised` | Product | #37, #38 | Custody and scoring | A scorecard from fresh tasks, all categories |
| L2 | `human_approval` | Model | #20, #23 | Broker and patch capture | A real approval, traced to the exact patch |
| L2 | `worker_isolation` | Model | #21, #22 | Specification, mock runner | Tests on the chosen host |
| L2 | `ci_controls` | Model | #26, #27 | Collector and 12 controls | All 12 passed, in use |
| L3 | `scorecard_independent` | Product | #38 | Scoring | At least 604 fresh tasks under the proposed thresholds |
| L3 | `specialist_evidence` | Product | #28 to #30, #33 to #36 | Checks per field | Signed review in each field |
| L3 | `independent_reproduction` | Product | #31 | Record format | Someone else rebuilds and reruns |
| L4 | `conflict_handling` | Model | #20, #23 | Leases and refusals | Several real agents working at once |
| L4 | `incident_rehearsal` | Model | #5, #40 | Incident records, budgets | A rehearsal with people |
| L4 | `release_traceability` | Product | #41 | Traceability graph | A real release. Neither product has one |
| L5 | `fresh_task_improvement` | Product | #32, #38, #39 | Matched comparison | Improvement on tasks never used before |
| L5 | `improvement_repeated` | Product | #32 | Experiment records | The same, a second time |
| L5 | `rollback_rehearsal` | Model | #43 | Rollback in the ledger | A rehearsal that restores a real earlier state |

| Option | Consequence |
|---|---|
| A. Confirm all | Claims can be judged against them once there are reviewers |
| B. Confirm L0 to L2 now, L3 to L5 after the first real scorecard | The first levels can start, and nothing far away is fixed without experience |
| C. Change some | `criteria.json` is code, so it needs a review like any other change |

Two points to decide with it:

- `history_reconciled` cannot be met while nobody compares the originals (decision 6).
- `release_traceability` at L4 means that no team level is possible before both products publish releases.

**Proposal.** B.

| | |
|---|---|
| Blocks | #43, and every claim about a level |
| Independent reviewer | `governance` |
| Goes on without it | Rules and tests of the ledger. No claim can be made |
