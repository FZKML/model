"""Reproduce the scripted one-checkpoint training, interruption, and withdrawal."""

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import offline

offline.install()

from fzkml_common import ContractError, canonical, load, payload_digest
from specialization_plan.protocol import protocol_record
from specialization_plan.rehearsal import NOW, rehearsal_inputs
from specialization_plan.training import LiveSnapshot, Runner, ScriptedTrainer, StudyInputs, run_record
from specialization_plan.training.manifest import METHODS, _roster, digest, pin, schedule
from specialization_plan.study import gaps

# Matches the S11 public synthetic oracle's fixture identity.
BASE = payload_digest({"synthetic_model": "one_linear_layer", "rows": 3, "columns": 4})
TARGET = "linear_weight"  # #171 configuration codes use underscores.
ORACLE_TARGET = "linear.weight"


def materials(method="lora", curriculum="phased", *, federated=False):
    items, dataset, split, study, design = rehearsal_inputs()
    config = {"optimizer": {"name": "adamw", "learning_rate_ppm": 10_000, "weight_decay_ppm": 0, "warmup_steps": 1},
              "dtype": "bfloat16", "sequence_tokens": 32, "batch_size": 2, "gradient_accumulation": 1}
    design["pins"]["base"] = BASE
    study["frozen_baseline"] = BASE
    for arm in study["arms"]:
        arm["base"] = BASE
        if arm["adapter_base"] is not None:
            arm.update(adapter_base=BASE, target_modules=[TARGET])
    for trial in design["candidates"]:
        if trial["target_modules"]:
            trial["target_modules"] = [TARGET]
        if trial["method"] == method:
            trial["training_config"] = pin(config)
            trial["optimizer"] = {"name": config["optimizer"]["name"], "configuration": pin(config["optimizer"])}
    study["gaps"] = gaps(study, split)
    protocol = protocol_record("synthetic:training-protocol", dataset=dataset, current_dataset=digest(dataset), items=items,
                               split=split, study=study, design=design, at=NOW)
    inputs = StudyInputs(protocol, dataset, split, study, items)
    roster, rights = _roster(inputs)
    tasks = sorted({row["task"] for row in roster})
    counts = dict.fromkeys(tasks, 1)
    phases = [{"steps": 4, "weights": [{"task": task, "weight": weight} for task, weight in counts.items()]}]
    if curriculum == "phased":
        counts["mathematics"] = 4
        counts["rust_generation_and_debugging"] = 4
    phases.append({"steps": 4, "weights": [{"task": task, "weight": weight} for task, weight in counts.items()]})
    script = ScriptedTrainer(tuple({"tokens": 32, "device_seconds": 1, "memory_bytes": 512,
                                    "storage_bytes": 32, "cost_micros": 1} for _ in range(8)))
    optional = {"backend": "scripted", "dependency_approval": "NOT_OBTAINED",
                "dependency_lock": pin("synthetic optional toolkit lock"),
                "proposed": {name: {"version": version, "artifact": pin(["synthetic wheel", name, version]), "license": license_}
                             for name, version, license_ in (("torch", "2.9.0", "BSD-3-Clause"),
                                                             ("transformers", "4.57.0", "Apache-2.0"),
                                                             ("peft", "0.17.1", "Apache-2.0"))}}
    federated_options = None
    if federated:
        federated_options = {
            "target": TARGET, "oracle_target": ORACLE_TARGET, "oracle": pin("S11 synthetic oracle #365 at 6170b9014b3b038f6bf8c975fcd3dbed28b32b5d"),
            "minimum_sites": 2, "sites": [{"site": f"site-{letter}", "rank_cap": rank,
                                          "train": pin(f"train-{letter}"), "holdout": pin(f"holdout-{letter}")}
                                         for rank, letter in enumerate("abc", 1)],
        }
    settings = dict(name=f"synthetic:training:{method}:{curriculum}", inputs=inputs, candidate=method, seed=2,
                    config=config, phases=phases, toolchain=optional,
                    budget={"steps": 8, "tokens": 320, "device_seconds": 9, "memory_bytes": 1024,
                            "storage_bytes": 512, "cost_micros": 10},
                    script=script.fingerprint(), at=NOW, federated=federated_options)
    record = run_record(**settings)
    state = LiveSnapshot(NOW, 0, digest(dataset), BASE, design["pins"]["tokenizer"], design["pins"]["template"],
                         design["pins"]["runtime"], frozenset(row["decision"] for row in rights))
    return settings, record, script, state


def rehearse(method, curriculum):
    settings, manifest, script, state = materials(method, curriculum)
    inputs = settings["inputs"]
    current = state

    def live():
        return current

    uninterrupted = Runner(manifest, inputs, script, live)
    partial = Runner(manifest, inputs, script, live)
    for position in range(settings["budget"]["steps"]):
        uninterrupted.step(expected_head=uninterrupted.head)
        if position < 3:
            partial.step(expected_head=partial.head)
    expected_head = partial.head
    try:
        partial.step(expected_head=expected_head, interrupt_before_commit=True)
    except ContractError as error:
        if error.code != "training_interrupted" or partial.head != expected_head:
            raise
    else:
        raise ContractError("training_interruption_missing")
    saved = [load(canonical(record)) for record in partial.checkpoints]
    resumed = Runner(manifest, inputs, script, live, checkpoints=saved, expected_head=expected_head)
    for _ in range(3, settings["budget"]["steps"]):
        resumed.step(expected_head=resumed.head)
    if resumed.checkpoints != uninterrupted.checkpoints:
        raise ContractError("training_resume_not_reproducible")
    finished = resumed.report()
    roster, rights = _roster(inputs)
    scheduled = schedule(roster, settings["phases"], settings["seed"], settings["config"]["batch_size"])
    by_task = {row["item"]: row["task"] for row in roster}
    coverage = dict(Counter(by_task[item] for batch in scheduled for item in batch))
    current = replace(current, revoked=frozenset({rights[0]["source"]}))
    stopped = resumed.report()
    return {"manifest": digest(manifest), "method": manifest["payload"]["candidate"]["method"],
            "curriculum": curriculum, "sampling_by_task": coverage, "completed": finished, "withdrawn": stopped,
            "exact_resume": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", choices=(*sorted(METHODS), "all"), default="all")
    parser.add_argument("--curriculum", choices=("phased", "uniform", "both"), default="both")
    args = parser.parse_args()
    methods = sorted(METHODS) if args.method == "all" else [args.method]
    curricula = ("uniform", "phased") if args.curriculum == "both" else (args.curriculum,)
    result = {"synthetic": True, "independent_acceptance": "NOT_OBTAINED",
              "runs": [rehearse(method, curriculum) for method in methods for curriculum in curricula]}
    print(canonical(result).decode())


if __name__ == "__main__":
    main()
