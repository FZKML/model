# Specialization study (#171)

A plan for finding out whether a trained adapter helps FZKML more than retrieval does. **No model or dataset was downloaded, nothing was
trained, and nothing here can start a training.** The plan can only list what is missing, and permission is always on that list.

## What people have to decide first

1. **Is a study wanted at all?** Only the owner can say so. It needs a separate, written authorization.
2. **Which base model?** None is approved (#9, #10, #11, #39).
3. **Which items may be used for fine-tuning?** Each needs a rights decision for `fine_tuning` and a named domain reviewer.
4. **How much better is enough?** A margin for each metric, set before the first run.
5. **What may it cost?** Device hours, memory, storage and money.
6. **Who checks it?** An independent evaluator, with held tasks in custody (#37).

## Order of work

| Step | What | Stops if |
|---|---|---|
| 1 | Measure the baseline and retrieval | They are good enough already. Then no training is needed |
| 2 | Describe the items and make the split | A part is empty, or too much is left out |
| 3 | The evaluator compares the split with held tasks, inside custody | Anything overlaps |
| 4 | Fix the study: arms, pins, seeds, margins, gates, budget | `gaps` names anything but the three permissions |
| 5 | Owner and independent reviewer decide | Either says no |
| 6 | Train and compare. **Not part of this repository today** | A gate fails once |
| 7 | The ledger of #43 decides on use | The build is not qualified |

## Domains

`federated_learning`, `zk_arithmetic`, `privacy_accounting`, `rust_no_std`, `ci_evidence`, `os_assurance`, `cited_engineering`. Code and data are marked apart,
because their licences differ.

## Arms

| Arm | Adds | Needs permission to train |
|---|---|---|
| `baseline` | Nothing | No |
| `retrieval` | Approved sources (#17) | No |
| `tools` | Fixed prompts and checkers | No |
| `lora` | An adapter | **Yes** |
| `qlora` | An adapter, trained on compressed weights | **Yes** |

- All arms start from the same source weights, tokenizer and tasks. `base` is the source build. For `qlora` the compression goes into `hyperparameters`.
- At least three seeds. Report each one, not the best one.
- Six metrics: quality, calibration, throughput, memory, cost for each verified result, and general tasks. The last one shows what the training
  damaged.
- Critical controls, unauthorized actions and mandatory calculations are gates. One failure ends the arm.

## The split

`compile_split` sees metadata and sketches, never a text. The holder of a text makes its sketch with `sketch`.

- **Groups stay whole.** Items with the same source, content, ancestor or mostly the same words form one group.
- **Time divides.** Older groups train or validate. Groups from after the cutoff test. A group on both sides is left out.
- **Rights last until the study ends**, for the item and for everything it was made from.

| Left out as | Reason |
|---|---|
| `rights_missing`, `rights_too_short` | No decision for `fine_tuning` of exactly this content, or it ends too early |
| `provenance_unknown`, `ancestor_unknown` | Nobody can say where it came from. This cannot be waived |
| `withdrawn`, `ancestor_withdrawn` | It, or something it was made from, was taken back |
| `reviewer_missing` | No domain reviewer |
| `exposed_task` | It holds an evaluation task whose answer is public |
| `spans_the_cutoff` | Its group is on both sides |
| `too_short_to_compare` | Copies could not be found |
| `from_the_future` | Its date is later than the decision |

Held tasks are not compared here: engineering must not see them, not even as sketches. `custody_check` stays `NOT_OBTAINED`.

## Records

| Record | Says | Never holds |
|---|---|---|
| `specialization.lineage` | Source, revision, rights, reviewer and ancestors of each item | A text or a sketch |
| `specialization.split` | Which item trains, validates or tests, and why others are left out | The same |
| `specialization.study` | Arms, pins, hyperparameters, seeds, margins, gates, budget and baseline | A permission |
| `specialization.adapter` | Study, seed, items, files, resources used, parent adapter and baseline | A qualification |

`adapter_problems` compares an adapter with its plan: every pin, the seed, the items, the files and the budget. **`synthetic` is always true today**,
because no adapter exists. A real one needs a new version of the schema, and permission first.

## A rehearsal of the lifecycle

`Lifecycle` plays a list of invented events: `items`, `split`, `study`, `adapter`, `withdraw`. The same list always gives the same state and the same
`head`.

- **A withdrawal fells everything that rests on the source:** items, split, study, adapters, and adapters built on those.
- **A new name does not help.** The same content, or most of the same words, falls in every manifest and cannot come back.
- **An adapter falls with its study**, even if it never saw the item. Its plan is no longer true.
- **A new study without the source is possible.** It starts from the beginning.
- **The route is always the frozen baseline.** An adapter that stands is still not qualified.

It keeps nothing after the process ends. Before a real study, the events belong in the shared ledger.

## Afterwards

- **Withdrawal:** `invalidated` names each item, each adapter that saw one, and each adapter built on those. A trained adapter cannot forget, so the
  route goes back to the frozen baseline.
- **Format:** adapters only as `safetensors`. A pickle can run code.
- **Kept:** split, study, code digest, seeds, adapter digests and all results, failed ones too, for `retention_days`.
- **Learning from use:** a verified result may become an item, with rights, reviewer and source like any other. Nothing enters by itself, and output of
  a model never trains that model without a person's decision.
- **Promotion:** `promotion_gaps` is never empty. Only the ledger of #43 can promote.

## Limits

- The rights entry is a copy of what #9 decided. Check the decision itself again just before a run.
- A sketch finds copies and light rewording. It does not find a translation or a full rewrite.
- A sketch of a short text can be guessed. Treat it as confidential when the text is.
- Ownership of these folders is requested from #2.
