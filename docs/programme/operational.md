# Path to an operational checkpoint (#255)

A synthetic gateway, draft proposal, passing CI job, or merged implementation describes engineering progress. Operational serving requires distinct grants and live evidence for the exact build, model, platform, purpose and scope.

[Operational dependency graph](operational.json) · [Programme status](status.md) · [Qualification ledger](../qualification/README.md)

## Read the dependency and qualification view

```sh
PYTHONPATH=src python3 docs/programme/operational.py --base BASE --report docs/programme/status/report-BASE_PREFIX.json
```

Supply the exact commit you are assessing and the sealed report published for it. The view verifies the report and its coverage, orders the stage dependencies, and loads the actual L0–L5 criteria. It copies issue delivery, implementation, checks and review claims into separate fields. A reported decision or level remains a recorded claim. Recheck current authorization and qualification through the responsible gate before use.

## Observable milestones

| Level | Evidence to collect under the existing criteria |
|---|---|
| L0 | 5 passing requirement verdicts on the register, history, source identity, rights and trust boundaries. Resolve the authoritative-register block first. |
| L1 | 4 passing verdicts, including pinned index, citation and withdrawal evidence and supervised comprehension `MET` on an exact model. |
| L2 | 4 passing verdicts, including the complete supervised scorecard, exact human authorization, worker isolation on the approved host and all 12 CI controls exercised successfully. |
| L3 | 3 passing verdicts, including the independent scorecard, specialist artifacts and independent reproduction on the matching platform. |
| L4 | 3 passing verdicts for conflict handling, an incident rehearsal on the bound host and verified release traceability. |
| L5 | 3 passing verdicts, including the paired improvement at the existing 95% confidence requirement, the repeat over two rounds and a rollback rehearsal. |

Every level also needs its lower levels, independent review, a current owner claim, the exact applicable product commits and platform, and operational observations. Use the existing threshold, separation, expiry, revocation and regression checks. Synthetic evidence remains ineligible.

## Work that can continue

Keep review packets, refusal tests, local reproducibility and capability comparisons on synthetic inputs. An approved baseline pilot can measure a single checkpoint with retrieval and tools before any separately authorized specialization study. The stable Python and Rust boundary sits at the existing schema and tool contracts. A native runtime must enter through approved intake and host qualification.

For owner decisions see [decisions.md](decisions.md) and [the #22 host packet](../infra/isolation/owner-decision.md). Stage completion is evaluated by the responsible rights, broker, verifier and readiness components.
