"""Run the specialization process on invented metadata and scored observations."""

import argparse
from collections.abc import Iterator, Mapping
from typing import Any

from fzkml_common import canonical, sha256

from .dataset import STRATEGY, compile_dataset, dataset_record
from .lifecycle import Lifecycle
from .manifests import adapter_manifest
from .protocol import BASELINES, GATES, METHODS, QUALITY, compare, protocol_record
from .split import sketch
from .study import GATES as STUDY_GATES
from .study import METRICS, assignment_digest, gaps

NOW, UNTIL, CUTOFF = "2030-06-01T00:00:00Z", "2030-12-01T00:00:00Z", "2030-03-01T00:00:00Z"
EARLY, LATE = "2030-01-01T00:00:00Z", "2030-04-01T00:00:00Z"
SEEDS = [1, 2, 3]
TARGETS = ["mathematics"]
DOMAIN = ("zk_arithmetic", "federated_learning", "rust_no_std", "os_assurance",
          "cited_engineering", "zk_arithmetic", "zk_arithmetic", "ci_evidence")


def _digest(label: str) -> str:
    return sha256(label.encode())


def invented_items() -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Produce visibly artificial, reproducible exercises and metadata."""
    rows, profiles, examples = [], {}, {}
    for number, (task, domain) in enumerate(zip(STRATEGY, DOMAIN, strict=True)):
        for variant in range(18):
            name = f"synthetic:item-{number}-{variant:02}"
            source = f"synthetic:source-{number}-{variant:02}"
            context = " ".join(_digest(f"{name}:{word}")[7:19] for word in range(32))
            exercise = {"synthetic": True, "recipe": "add_counts", "inputs": [number, variant], "answer": number + variant,
                        "context": context}
            data = canonical(exercise)
            digest = sha256(data)
            row = {"id": name, "domain": domain, "kind": "data", "source": source, "revision": "1",
                   "content_sha256": digest, "sketch": sketch(data.decode()), "observed_at": EARLY if variant < 15 else LATE,
                   "derived_from": [], "disclosure": "complete", "rights": {"operation": "fine_tuning", "artifact_digest": digest,
                                                                           "expires_at": "2031-01-01T00:00:00Z"},
                   "reviewer": "synthetic:reviewer", "exposed": False, "withdrawn": False}
            profiles[name] = {"family": f"synthetic:family-{number}-{variant // 3:02}", "task": task,
                              "source_artifact": _digest(source), "rights_decision": _digest(f"invented-rights:{name}")}
            examples[name] = exercise
            rows.append(row)
    return rows, profiles, examples


def rehearsal_inputs() -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    items, profiles, examples = invented_items()
    dataset = dataset_record("synthetic:study-data", items, profiles=profiles, examples=examples,
                             preprocessing_code=_digest("synthetic:generator"), preprocessing_config=_digest("synthetic:config"),
                             at=EARLY, policy_epoch=0)
    current = dataset["envelope"]["digest"]
    split = compile_dataset(dataset, items, expected_dataset=current, current_dataset=current, cutoff=CUTOFF,
                            now=NOW, until=UNTIL, seed=495)
    pins = {field: _digest(f"synthetic:{field}") for field in ("base", "tokenizer", "template", "runtime", "evaluation_protocol",
                                                                "prompt", "retrieval", "tools")}
    pins["exposure_snapshot"] = split["exposure_snapshot"]
    training = {"training_code": _digest("synthetic:code"), "target_modules": ["synthetic_projection"], "rank": 8}
    arms = []
    for name in (*BASELINES, "lora", "qlora"):
        is_trained = name in {"lora", "qlora"}
        arms.append({"arm": name, **{key: pins[key] for key in ("base", "tokenizer", "runtime")},
                     "adapter_base": pins["base"] if is_trained else None, "adapter_tokenizer": pins["tokenizer"] if is_trained else None,
                     "hyperparameters": [{"name": "learning_rate", "value": "0.01"}] if is_trained else None,
                     **(training if is_trained else {"training_code": None, "target_modules": [], "rank": None})})
    study = {"schema_version": "1.1.0", "domains": sorted(set(DOMAIN)), "split": split["items_sha256"],
             "split_assignment": assignment_digest(split), "arms": arms, "seeds": SEEDS,
             "metrics": [{"name": name, "direction": "min" if name in {"memory", "cost_per_verified_result"} else "max",
                          "margin": "0.05"} for name in sorted(METRICS)], "gates": sorted(STUDY_GATES),
             "budget": {"device_hours": 1, "memory_bytes": 1024, "storage_bytes": 1024, "cost_micros": 100},
             "frozen_baseline": pins["base"], "adapter_format": "safetensors", "retention_days": 90,
             "authorization": "NOT_OBTAINED"}
    study["gaps"] = gaps(study, split)
    design = {"pins": pins, "seeds": SEEDS, "thresholds": {"minimum_families_per_task": 1, "minimum_gain_ppm": 50_000,
              "maximum_regression_ppm": dict.fromkeys(QUALITY, 10_000), "minimum_throughput_ratio_ppm": 800_000,
              "maximum_observed": {"peak_memory_bytes": 1024, "cost_per_verified_result_micros": 100}},
              "candidates": [_candidate(name, training) for name in METHODS]}
    return items, dataset, split, study, design


def _candidate(name: str, training: dict[str, Any]) -> dict[str, Any]:
    plan = {"id": name, "method": name, "tasks": TARGETS, **training,
            "training_config": _digest(f"synthetic:configuration:{name}"),
            "optimizer": {"name": "synthetic:optimizer", "configuration": _digest("synthetic:optimizer")},
            "budget": {"steps": 100, "tokens": 1000, "device_seconds": 10, "memory_bytes": 1024},
            "quantization": None, "parents": []}
    if name in {"sft", "composition"}:
        plan.update(rank=None, target_modules=[])
    if name == "composition":
        plan.update(training_code=None, training_config=None, optimizer=None, budget=dict.fromkeys(plan["budget"], 0),
                    parents=[_digest("synthetic:component-a"), _digest("synthetic:component-b")])
    if name == "continual":
        plan["parents"] = [_digest("synthetic:parent")]
    if name == "qlora":
        plan["quantization"] = {"format": "nf4", "compute_dtype": "bfloat16", "configuration": _digest("synthetic:quantization")}
    return plan


def observations(protocol: Mapping[str, Any], split: Mapping[str, Any], dataset: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """Invent outcomes to exercise the gates. These values are examples, never measured model results."""
    targets = {row["item"] for row in dataset["payload"]["profiles"] if row["task"] in TARGETS}
    for part in ("validation", "test"):
        for name in (*BASELINES, *METHODS):
            for case in split[part]:
                for seed in SEEDS:
                    quality = 700_000 if name in BASELINES or case not in targets else 800_000
                    if name == "sft" and case in targets and part == "test":
                        quality = 700_000
                    gates = dict.fromkeys(GATES, False)
                    gates["privacy_violation"] = name == "continual"
                    yield {"schema_version": "1.0.0", "synthetic": True, "protocol": protocol["envelope"]["digest"],
                           "artifact": split["items_sha256"], "arm": name, "case": case, "seed": seed, "status": "complete",
                           "gates": gates, "metrics": {**dict.fromkeys(QUALITY, 900_000), "quality": quality, "throughput": 200,
                                                        "peak_memory_bytes": 512, "cost_per_verified_result_micros": 50}}


def rehearse() -> dict[str, Any]:
    items, dataset, split, study, design = rehearsal_inputs()
    current = dataset["envelope"]["digest"]
    protocol = protocol_record("synthetic:study", dataset=dataset, current_dataset=current, items=items,
                               split=split, study=study, design=design, at=NOW)
    result = compare(protocol, split, dataset, observations(protocol, split, dataset), current_dataset=current, at=NOW)
    state = Lifecycle()
    trained_on = [item for item in items if item["id"] in split["train"]][:1]
    files = {path: _digest(path) for path in ("adapter_config.json", "adapter_model.safetensors")}
    settings = {"study": study, "split": split, "arm": "lora", "seed": 1, "items": trained_on, "files": files,
                "used": dict.fromkeys(study["budget"], 1)}
    for event, body in [("items", items), ("split", split), ("study", study),
                        ("adapter", adapter_manifest("synthetic:adapter-a", **settings)),
                        ("adapter", adapter_manifest("synthetic:adapter-b", **settings)),
                        ("compose", {"schema_version": "1.0.0", "synthetic": True, "name": "synthetic:composition",
                                     "components": ["synthetic:adapter-a", "synthetic:adapter-b"], "operation": "stack"}),
                        ("retire", {"name": "synthetic:adapter-a"}), ("withdraw", {"sources": [trained_on[0]["source"]]})]:
        state.apply({"event": event, "body": body})
    return {"synthetic": True, "dataset": current, "split": assignment_digest(split),
            "part_sizes": {part: len(split[part]) for part in ("train", "validation", "test")},
            "protocol": protocol["envelope"]["digest"], "comparison": result,
            "lifecycle_head": state.head, "rollback": state.route("synthetic:composition")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(canonical(rehearse()).decode("utf-8"))


if __name__ == "__main__":
    main()
