# Public FZKML engineering curriculum (#257)

The curriculum supplies deterministic, synthetic practice for one checkpoint. It progresses from mathematics, algorithms, data structures, Python and Rust through learning systems, defensive security and cryptographic API use, proof systems, federation and mixed engineering. Each task records exact source and fixture revision, classified skills and prerequisites, language, difficulty, and one or more scoped reference checks. The case catalogue contains 74 tasks. Twenty-four cross at least two stages and require the outputs of separate checks for a common fixture decision.

Run the rehearsal from the repository root with its locked Python dependencies.

```sh
PYTHONPATH=src python3 -m specialization_plan.curriculum.synthetic > curriculum-card.json
python3 tools/run_tests.py test_curriculum test_specialization_rehearsal test_specialization_lifecycle
python3 tools/check.py
```

## Verified examples and one-checkpoint handoff

The synthetic catalogue contains input facts and explicit answer keys. The compiler recomputes each numeric or boolean assertion through #171's deterministic reference checks. A boolean receives stricter type checking than an integer. It binds the check to the topic, exact input values, source revision and artifact. Mixed scenarios recompute a fixture disposition from all applicable guards. The checks cover finite fixture counts, caps and exact identity comparisons. A passing fixture says nothing about untested prose, proof validity, encryption security, actual privacy parameters, or a model's ability to solve the task. Free-text answers and model generation are outside this contract.

The compiler emits a sealed `specialization.dataset`, matching `split-1.1.0` assignment, metadata items and the exact public-exposure inputs expected by S24. The dataset projection uses one checked scalar exercise per task. The sealed curriculum card pins the full task record and records all supporting check identities and dispositions. The CLI outputs the card and the withdrawal report. Metadata and scoped check digests are sufficient for inspection without including prompts, answers, or private screening inputs.

The card reports stage, topic, language, difficulty, domain, retention, negative-case and site coverage, and suggests inverse-frequency integer domain weights. Each partition includes general software-engineering retention fixtures. The train partition must represent all topics and stages, reserve at least 10% for general retention and keep any one primary domain at or below 50%. The source-family cap is four examples. S24 can use these observations to preregister task weights. Real sampling and competence retention still require a separately approved study and evaluator.

## Splits and custody

The compiler reuses #171's seeded family, source, artifact, ancestor and similarity grouping. The fixed cutoff places later groups in the synthetic test partition. The seeded assignment selects early validation families. A site must have an explicit, single partition, and a mismatch between the site cohort and the family/time assignment rejects the compile. These synthetic sites are fixture labels. Any future federated data requires independently resolved membership lineage and #241 evidence where applicable.

The compiler rejects repeated or reworded public examples and exact duplicate structured inputs. It also checks the pinned public exposure inventory. A separate opaque screening receipt must match the candidate corpus, public exposure inventory, current custody inventory, policy epoch and validity window. Missing, stale, uncertain or overlapping receipts block admission. The public CLI rehearses the separate screening role with invented prompts. Those checks do not prove general semantic disjointness. A real custodian under #37 must screen against protected practice and held-out commitments in its own boundary. Confidential prompts, fingerprints and answers must stay there. This is public practice in all three partitions, including the partition labelled test. Independent acceptance and custody certification remain `NOT_OBTAINED`.

## Rights, lineage and withdrawal

The synthetic boundary receives exact source rights references from its caller rather than asking scenario text for permission. Each one binds principal, operation, source and artifact, task record, epoch and expiry. A retrieval or training grant cannot substitute for fine-tuning. The example projection retains the opaque decision and source lineage. It is an offline rehearsal with no live authority. A future approved caller must use #9 to validate the exact operation, principal, purpose and current state. #3/#4/#7/#8 retain control of the private Drive register, archival and source identities. Only approved opaque provenance references may cross that handoff. This module has no Drive connector.

Withdrawal produces a later sealed #171 dataset with an exact supersession link and tombstones for affected source bytes and descendants. Existing dataset pins cease to be current. A successor compilation can take the previous dataset to preserve tombstones. An adapter that used an affected item and any adapter derived from it receive a frozen-baseline route. This rehearses dependency invalidation under #243. It supplies no deletion receipt or actual training authority. Private corpus ingestion, model acquisition, training and qualification need separate owner decisions and independent evaluation.
