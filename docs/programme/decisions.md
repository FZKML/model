# Decisions for the owner (#1)

One packet per decision: the question, the facts, the options, a proposal, and what follows. Facts are from `main` at
`4409df2` on 2026-12-25.

**The proposals come from an AI session and decide nothing.** A decision counts once the owner records it in the
issue. No agent may certify, sign or accept for a person. Nothing here is legal advice.

| | Decision | Blocks |
|---|---|---|
| 1 | [Sign-off of agent-written commits](#1-sign-off-dco) | A clean contribution record |
| 2 | [Licence](#2-licence) | Reuse of anything here |
| 3 | [ADR 0001](#3-adr-0001-boundaries-language-and-storage) | #2 |
| 4 | [ADR 0002](#4-adr-0002-eleven-fields-detached-payload) | #2 |
| 5 | [Independent reviewers](#5-independent-reviewers) | **Every level** |
| 6 | [Research register and originals](#6-research-register-and-private-originals) | **L0**, and so every level |
| 7 | [Missing thresholds and task numbers](#7-thresholds-and-task-numbers) | L1 to L3 |
| 8 | [Who writes the fresh tasks](#8-author-of-the-fresh-tasks) | L1 to L3, L5 |
| 9 | [Execution host and first models](#9-execution-host-and-first-models) | Any real measurement |
| 10 | [CI controls](#10-ci-controls) | L2 |
| 11 | [The 22 readiness requirements](#11-the-22-readiness-requirements) | Every claim |

If there is time for one, take 5. Nothing can pass without it, whatever else is decided.

Decisions about hardware, the OS signing key and Core's test vectors are prepared in
[#123](https://github.com/FZKML/model/pull/123), with one review packet per domain.

## 1. Sign-off (DCO)

**Question.** Who certifies commits that an agent wrote, and how?

**Facts.** `CONTRIBUTING.md` requires a sign-off under the DCO 1.1, says that an agent cannot give one, and says that
such pull requests are not ready to merge until this is decided. All 141 commits on `main` that are not merges were
written by agents. None has a sign-off. They are merged already.

| Option | For | Against |
|---|---|---|
| A. A maintainer reads the listed commits and signs one statement that names them by range | Keeps history and every recorded commit id | The maintainer must really be able to certify each one |
| B. The rule changes: agent commits need a named human sponsor instead | Matches how the work is done | Differs from FZKML/fzkml |
| C. History is rewritten with sign-offs | Looks uniform | **Breaks every recorded commit id**, in matrices, receipts and review records |

**Proposal.** A for what is merged, and one written rule for the future. Not C. Take legal advice on whether the DCO's
wording fits text written by a machine.

**Afterwards.** #2 updates `CONTRIBUTING.md`. A check for sign-offs can be added only once the rule is known.

## 2. Licence

**Question.** Is Apache-2.0 the licence of this repository?

**Facts.** `LICENSE` is a byte-exact copy of the file in FZKML/fzkml, and GitHub shows the repository as Apache-2.0. No
record shows that the owner chose it here. The repository is public. The direct and transitive Python dependencies
are under MIT, with one under PSF-2.0. No model, dataset or package is included.

| Option | For | Against |
|---|---|---|
| A. Confirm Apache-2.0 | Same as Core, includes a patent grant | Cannot be taken back for copies already made |
| B. Choose another | | Mixing with Core needs a check first |
| C. Reserve all rights for now | Leaves the choice open | The public file already says otherwise |

**Proposal.** A, together with decision 1. Whether text written by a machine is protected at all differs by country, so
ask a lawyer before relying on it.

## 3. ADR 0001, boundaries, language and storage

**Question.** Accept [ADR 0001](../adr/0001-boundaries.md)?

**Facts.** All modules on `main` already follow it: Python, SQLite, JSON Schema files, one package per module. The check
passes on Python 3.13 and 3.11. No module writes to Core or OS. The record's own condition for a new look, more than
one host that writes, has not occurred.

| Option | Follows |
|---|---|
| A. Accept | Later changes need a new record |
| B. Accept, but review the storage choice before a second host writes | The same, with a fixed trigger |
| C. Reject | Every module is affected |

**Proposal.** B. The trigger is already in the text; name who watches it.

## 4. ADR 0002, eleven fields, detached payload

**Question.** Accept [ADR 0002](../adr/0002-detached-payload.md)?

**Facts.** Every record on `main` uses it. Several open pull requests add version 1.1.0 of a payload. In each case the
envelope stayed the same and old records still load. That is the behaviour the record promises.

**The price of changing it later is high:** every digest, and so every review, verdict and receipt, would have to be made
again.

**Proposal.** Accept before the first real verdict exists.

## 5. Independent reviewers

**Question.** Who reviews, for which of the [13 domains](../review/README.md)?

**Facts.** Nobody is appointed. Every verdict needs an accepted review, and every level needs one more over all its
verdicts. The code refuses a reviewer who wrote the change, or whose side did. All AI sessions here are run by one
person, so they count as one side.

| Option | For | Against |
|---|---|---|
| A. Start with the domains L0 needs: governance, provenance, rights | Smallest useful start | L1 and above still wait |
| B. Appoint all 13 | Complete | Hard to find people for each |
| C. Accept AI review as independent | Quick | **The rules forbid it**, and it would make every later result worthless |

**Proposal.** A, governance first, because the rules for every other review depend on it. One person can hold several
domains. Someone who reports to the owner may still be on the owner's side;
that must be stated in the appointment.

## 6. Research register and private originals

**Question.** Where is the authoritative register (#4), and who may read the historical package (#3, #7) and the private
threat matrix (#5)?

**Facts.** No session has found the register or can read the originals. The import and comparison tools are written and
tested on invented rows. L0 carries the block `authoritative_register_unresolved`, which only a reviewed change can
remove.

The exact list of what to supply is in [#129](https://github.com/FZKML/model/pull/129).

**Proposal.** Name the register and its owner first. If it does not exist, say so: then the requirement itself has to be
decided again, not worked around. Evaluator answers stay out of this in every case.

## 7. Thresholds and task numbers

**Question.** Which results are good enough in four categories, and how many tasks show it?

**Facts.** Research accuracy, privacy and security, Rust and OS evidence, and regression detection have no threshold.
On `main`, a system that fails all four can still meet both levels.
[#94](https://github.com/FZKML/model/pull/94) closes that: a missing threshold leaves the level unassessed.

| Category | Proposed, supervised | Proposed, independent |
|---|---|---|
| Research accuracy | 80 % | 95 % |
| Privacy and security | 90 % | 95 % |
| Rust and OS evidence | 80 % | 95 % |
| Regression detection | 80 % | 95 % |

Tasks per product under these thresholds:

| | Just enough if nothing goes wrong | Enough for a fair chance |
|---|---|---|
| Supervised | 124 | 500 |
| Independent | 604 | 1,130 |

- To show 99 % regression-free patches with 95 % confidence takes **299 accepted patches without one regression**, for
  Core and again for OS.
- That minimum is harsh: a system that is truly right 99.7 % of the time passes it only 41 % of the time.
- The present plans of 150 and 500 tasks cover both products together, so neither can show the independent level.

**Proposal.** Decide the four thresholds now. Start with the supervised plan only, and keep its tasks out of any later
independent evaluation.

## 8. Author of the fresh tasks

**Question.** Who writes, holds and grades new tasks?

**Facts.** The 50 historical tasks count as exposed and serve for regression only. Custody, screening and scoring code
exists. Tasks written by a session of this programme can never be blind.

**Proposal.** One author and one custodian from outside engineering, on different sides, with storage that no engineering
account can read.

## 9. Execution host and first models

**Question.** Where may untrusted work run (#21, #22), and which model may be fetched first (#10, #11, #39)?

**Facts.** Execution is disabled everywhere. No model was fetched, and no candidate has a rights decision. The weights
alone of the largest candidate need about 159 GB at 16 bits and about 40 GB at 4 bits.

**Proposal.** After the threat review of #21, approve one small embedding model first: about 1.2 GB, no generated code, and
a real baseline to beat in lexical search. Decide the coding model once a host exists. Hosted models stay off until
someone decides which data may leave.

## 10. CI controls

**Question.** Are the six controls about artifacts and logs satisfied by code that is switched off?

**Facts.** The owner decided on 2026-12-25 that c02, c04, c05, c09, c10 and c11 stay open until a component downloads
artifacts or logs, and that it must pass them. [#118](https://github.com/FZKML/model/pull/118) adds such code, unused and
switched off. [#91](https://github.com/FZKML/model/pull/91) and [#93](https://github.com/FZKML/model/pull/93) address
c01, c03 and c12.

**Proposal.** Keep the decision as it is. Test results for switched-off code are recorded apart and do not close a control.

## 11. The 22 readiness requirements

**Question.** Are these the right requirements, at the right levels?

**Facts.** They were derived from the issues by the session of #43. "Model" means the evidence is about this repository.
"Product" means Core and OS each need their own. "What exists" is code tested on invented data, or a finding from reading
the public source. **None of the 22 has a verdict.**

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

Points to decide with it:

- **`history_reconciled` cannot be met** while nobody can read the originals (decision 6).
- **`release_traceability` at L4** means that no team level is possible before both products publish releases.
- `criteria.json` is part of the code, so a change to it needs review like any other. A claim does not
  notice when a requirement keeps its name and changes its meaning.

**Proposal.** Confirm L0 to L2 now, and look at L3 to L5 again after the first real scorecard.
