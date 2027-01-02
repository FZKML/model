#!/usr/bin/env python3
"""Rehearse a matched, single-checkpoint comparison using inert replies."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))

import offline

from fzkml_common import ContractError, canonical, load, reference, sha256
from observability.capacity import cache_bytes
from routing import MockProvider, Reply, compare, plan, run

BUNDLE = Path(__file__).with_name("bundle.json")
LAYOUTS = BUNDLE.parent.parent / "layouts"
BASELINE = "retrieval_only"
DOMAINS = {
    "rust": ("coding", "compile_and_regression_tests_with_independent_review"),
    "python": ("coding", "reproduce_scientific_python_outputs_and_regression_tests"),
    "scientific_reasoning": ("generalist", "verify_assumptions_citations_and_reproducibility"),
    "mathematics": ("mathematical_reasoning", "exact_recomputation"),
    "cryptographic_conformance": ("generalist", "published_known_answer_and_contract_verification"),
}
CONTEXT_TOKENS = 8192


def _candidates(bundle):
    """Resolve only catalogue metadata pinned in the existing operator dossier."""
    layouts = [load(path.read_bytes()) for path in sorted(LAYOUTS.glob("*.json"))]
    by_subject = {record["envelope"]["subject"]["id"]: record for record in layouts}
    pins = {}
    for item in bundle["envelope"]["inputs"]:
        if item["role"] == "layout":
            record = by_subject.get(item["id"])
            if record is None or reference("layout", record) != item or record["envelope"]["kind"] != "metrics.layout":
                raise ContractError("layout_mismatch")
            pins[item["id"]] = record

    rows = []
    for candidate in bundle["payload"]["routes"]:
        model_name = candidate["source"]["repository"].rsplit("/", 1)[-1].lower()
        layout = pins.get(f"metrics:layout:{model_name}")
        if (
            layout is None or layout["payload"]["context_tokens"] != candidate["catalogue_context_tokens"]
            or layout["payload"]["context_tokens"] < CONTEXT_TOKENS
        ):
            raise ContractError("layout_mismatch")
        body = layout["payload"]
        rows.append({
            "route": candidate["route"], "source": candidate["source"], "publisher_license": candidate["publisher_license"],
            "weight_format": candidate["weight_format"], "precision": body["precision"],
            "catalogue_context_tokens": candidate["catalogue_context_tokens"], "layout": layout["envelope"]["digest"],
            "stated_weight_bytes": body["weights_bytes"]["value"],
            "estimated_kv_bytes_at_matched_context": cache_bytes(body["cache"], CONTEXT_TOKENS),
            "capacity_gaps": candidate["capacity_gaps"], "host_fit": "UNASSESSED",
        })
    return rows


def _replay_domain(domain, role, protocol, bundle):
    tasks = [f"synthetic:{domain}:{number}" for number in range(2)]
    prompts = {task: f"Invented pilot fixture {task}" for task in tasks}
    settings = {"prompt": sha256(canonical(prompts)), "temperature_milli": 0, "seed": 1,
                "context_tokens": CONTEXT_TOKENS, "max_output_tokens": 256}
    shared = {kind: sha256(f"synthetic:{kind}".encode()) for kind in ("engine", "tools")}
    arms = []
    for name in bundle["payload"]["trial_design"]["arms"]:
        components = {kind: sha256(f"synthetic:{name}:{kind}".encode()) for kind in ("weights", "tokenizer", "template")}
        arms.append({"id": name, "placement": "local", "mock": True,
                     "components": {**shared, **components, "quantization": "none"}, "settings": settings})
    rules = {
        "schema_version": "1.0.0", "role": role, "baseline": BASELINE, "arms": arms, "tasks": tasks,
        "protocol": sha256(canonical(protocol)), "hardware": "synthetic rehearsal", "order_seed": 1,
        "budget": {"attempts": 1, "task_ms": 100, "peak_bytes": 1024, "arm_cost_micros": 10},
        "confidence_percent": 95, "min_pairs": 2,
    }
    envelope = bundle["envelope"]
    planned = plan(rules, created_at=envelope["created_at"], policy_epoch=envelope["policy_epoch"])
    providers = {arm["id"]: MockProvider(arm["components"], {
        task: (Reply("invented response", elapsed_ms=10, peak_bytes=128),) for task in tasks
    }, []) for arm in arms}
    trials = run(planned, providers, prompts)
    grades = {arm["id"]: dict.fromkeys(tasks) for arm in arms}
    result = compare(planned, trials, grades, created_at=envelope["created_at"])
    return {"plan": planned, "result": result}


def comparison():
    bundle = load(BUNDLE.read_bytes())
    bundle_plan = bundle["payload"]
    if (bundle["envelope"]["kind"] != "model.pilot_bundle" or bundle_plan["status"] != "PREPARATION_BLOCKED"
            or bundle_plan["trial_design"]["arms"] != [BASELINE, "generalist", "coding"]):
        raise ContractError("pilot_bundle_changed")
    candidates = _candidates(bundle)
    protocol = {
        "bundle": bundle["envelope"]["digest"], "runtime": bundle_plan["runtime"], "context_tokens": CONTEXT_TOKENS,
        "criteria": {name: criterion for name, (_, criterion) in DOMAINS.items()},
        "selection_rule": "one_checkpoint_must_meet_every_independently_reviewed_domain_threshold_and_resource_cap",
        "missing": ["held_out_evaluator_thresholds", "verified_artifact_and_runtime", "measured_host_and_budget"],
    }
    return {"synthetic": True, "status": "UNASSESSED", "authorizes_run": False, "selected": None,
            "protocol": protocol, "candidates": candidates,
            "domains": {name: _replay_domain(name, role, protocol, bundle) for name, (role, _) in DOMAINS.items()}}


def main():
    offline.install()
    argparse.ArgumentParser(description=__doc__).parse_args()
    sys.stdout.buffer.write(canonical(comparison()) + b"\n")


if __name__ == "__main__":
    main()
