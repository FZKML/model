"""Reproduce synthetic package, runtime parity, release selection and rollback."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
import offline

offline.install()

from fzkml_common import ContractError, canonical, load, loads, seal, sha256
from model_manifest import weights_digest
from readiness.release import observe, package, protocol, rehearse

START = "2030-01-01T00:00:00Z"
PREVIOUS = "2030-01-02T00:00:00Z"
BUILT = "2030-01-03T00:00:00Z"
OBSERVED = "2030-01-04T00:00:00Z"
EXPIRES = "2030-02-01T00:00:00Z"
ACTOR = {"id": "synthetic:builder", "role": "model_builder"}
SIZES = {"bf16": 2_000_000_000, "fp16": 2_000_000_000, "int8": 1_000_000_000, "int4": 500_000_000,
         "fp32": 4_000_000_000}


def pin(value):
    return sha256(canonical(value))


def input_model(name, *, components, template, base=None, quantization=None, adapters=()):
    payload = template | {
        "name": f"synthetic:{name}", "components": sorted(deepcopy(components), key=lambda item: item["name"]),
        "adapters": list(adapters), "quantization": quantization, "loads_repository_code": False,
        "base_model": None if base is None else {
            "id": base["envelope"]["subject"]["id"], "digest": base["envelope"]["digest"],
        },
    }
    return seal(kind="model.manifest", subject_id=f"synthetic:model:{name}", payload=payload,
                created_at=START, policy_epoch=0, purpose="synthetic_test", actor=ACTOR)


def _component(template, name, role, format_, artifact, *, size=64, shard=None):
    return {"name": name, "role": role, "format": format_, "artifact_digest": artifact, "size": size,
            "shard": shard, "identity": f"source:acquired_artifact:{pin(name + artifact)[7:]}",
            "license": dict(template["license"])}


def base_model():
    data = load((ROOT / "tests/fixtures/model/valid/manifest-tokenizer-settings.json").read_bytes())["payload"]
    existing = [item for item in data["components"] if item["role"] not in (
        "weights", "weights_index", "adapter_config", "adapter_weights", "quantizer",
    )]
    first = existing[0]
    existing.extend([
        _component(first, "prompt.txt", "chat_template", "text", pin("synthetic chat template")),
        _component(first, "base.safetensors", "weights", "safetensors", pin("synthetic bf16 weights"),
                   shard={"index": 1, "count": 1}, size=SIZES["bf16"]),
    ])
    return input_model("base", components=existing, template=data)


def review(build_digest, expires=EXPIRES):
    return seal(kind="model.qualification", subject_id="synthetic:prior-review", purpose="synthetic_test",
                payload={"schema_version": "1.0.0", "build_digest": build_digest, "expires_at": expires,
                         "evaluations": [{"dataset": {"id": "synthetic:practice", "digest": pin("evaluation record")},
                                          "splits": ["practice"]}]},
                created_at=PREVIOUS, policy_epoch=0, actor={"id": "synthetic:reviewer", "role": "reviewer"},
                outcome="PASS", reasons=["fixture_only"])


def build_package(base, engine, device, precision, *, fallback=None, fallback_approval=None, adapter=None, approval=None):
    name = f"{device}_{engine}_{precision}" + ("_merged" if adapter is not None else "")
    base_data = base["payload"]
    existed = base_data["components"]
    source_weights = weights_digest(base_data)
    format_ = "gguf" if engine == "llama_cpp" else "safetensors"
    runtime = existed[0]
    image, tool, recipe = pin([engine, device, "image"]), pin([engine, "converter"]), pin([engine, precision, device, "recipe"])
    new = [item for item in existed if item["role"] not in ("weights", "runtime")]
    new.append(_component(runtime, "release.img", "runtime", "runtime_image", image))
    stages = []
    input_weights = source_weights
    if adapter is not None:
        input_weights = pin([adapter["envelope"]["digest"], "merged weights"])
        stages.append({"operation": "merge_adapter", "input": source_weights, "output": input_weights,
                       "tool": pin("merge tool"), "recipe": pin("merge recipe"), "provenance": pin("merge receipt")})
    operation = "quantize" if precision.startswith("int") else "convert"
    distinct = engine == "llama_cpp" or precision != "bf16" or adapter is not None
    if distinct:
        new.append(_component(runtime, f"release.{format_}", "weights", format_, pin([name, "weights"]),
                              size=SIZES[precision], shard={"index": 1, "count": 1}))
    else:
        new.append(next(item for item in existed if item["role"] == "weights"))
    quantization = None
    if operation == "quantize":
        new.append(_component(runtime, "converter.tar", "quantizer", "source_archive", tool))
        quantization = {"scheme": precision, "bits": int(precision[3:]), "parameters_digest": recipe,
                        "quantizer": "converter.tar", "source_weights_digest": input_weights}
    build = input_model(name, components=new, template=base_data, base=base, quantization=quantization)
    if distinct:
        stages.append({"operation": operation, "input": input_weights, "output": weights_digest(build["payload"]),
                       "tool": tool, "recipe": recipe, "provenance": pin([name, "conversion receipt"])})
    release = package(base, build, name=name, runtime={"engine": engine, "device": device, "version": "fixture-1",
                      "binary": pin([engine, "binary"]), "image": image, "context_tokens": 8192},
                      source_precision="bf16", precision=precision, precision_evidence=pin("synthetic dtype receipt"),
                      conversion=stages, policy_epoch=0, created_at=PREVIOUS if fallback is None else BUILT,
                      expires_at=EXPIRES, fallback=fallback, fallback_approval=fallback_approval,
                      adapter=adapter, approval=approval)
    return release, build


def plan():
    return protocol(loads(Path(__file__).with_name("protocol.json").read_bytes()), created_at=START, policy_epoch=0)


def observation(release, rules):
    body = release["payload"]
    device, precision = body["runtime"]["device"], body["precision"]
    host = {"identity": pin([device, "synthetic host"]), "device": device, "ram_bytes": 4_000_000_000,
            "accelerator_bytes": 0 if device == "cpu" else 4_000_000_000, "shared_bytes": None,
            "measured_at": OBSERVED, "expires_at": EXPIRES}
    index = tuple(SIZES).index(precision)
    elapsed, cost = (120, 55) if precision == "fp32" else (90 - index * 12, 40 - 5 * index)
    rows = []
    for number, task in enumerate(rules["payload"]["tasks"]):
        for phase in ("cold", "warm"):
            tokens = [1, 41 + number, 4, 2]
            correct = precision != "int4" or task["domain"] != "cryptography"
            rows.append({
                "task": task["id"], "phase": phase, "prompt": task["prompt"],
                "rendered_prompt": pin(["synthetic system template", task["id"]]), "token_sequence": pin(tokens),
                "input_tokens": len(tokens), "output_tokens": 11,
                "tool_schema": rules["payload"]["tool_schema"], "tool_result": task["tool_result"],
                "numeric_result": task["numeric_result"], "shape_valid": True, "grade": "verified" if correct else "incorrect",
                "critical_failures": 0 if correct else 1, "elapsed_ms": elapsed + (30 if phase == "cold" else 0),
                "cost_micros": cost, "peak_ram_bytes": SIZES[precision] + 300_000_000 if device == "cpu" else 600_000_000,
                "peak_accelerator_bytes": 0 if device == "cpu" else SIZES[precision] + 120_000_000,
            })
    return observe(release, rules, host=host, rows=rows, created_at=OBSERVED, policy_epoch=0)


def cell(device):
    base = base_model()
    rules = plan()
    main_engine = "llama_cpp" if device == "cpu" else "vllm"
    baseline, model = build_package(base, main_engine, device, "bf16")
    releases = [baseline]
    prior = review(baseline["payload"]["build_parts"]["build"])
    evidence = {item["envelope"]["digest"]: item for item in (base, model, prior)}
    engines = (main_engine,) if device == "cpu" else (main_engine, "llama_cpp")
    for engine in engines:
        for precision in SIZES:
            if engine == main_engine and precision == "bf16":
                continue
            release, model = build_package(base, engine, device, precision, fallback=baseline, fallback_approval=prior)
            releases.append(release)
            evidence[model["envelope"]["digest"]] = model
    observations = [observation(release, rules) for release in releases]
    return rules, baseline, releases, observations, evidence


def demo(device):
    inputs = cell(device)
    choice = rehearse(*inputs, now=OBSERVED, policy_epoch=0)
    current = choice["payload"]["selected"]
    fallback = inputs[1]["envelope"]["digest"]
    if current is None or current == fallback:
        raise ContractError("synthetic_release_selection_failed")
    rollback = rehearse(*inputs, now=OBSERVED, policy_epoch=0, current=current, revoked=frozenset({current}))
    stop = rehearse(*inputs, now=OBSERVED, policy_epoch=0, current=current, revoked=frozenset({current, fallback}))
    if rollback["payload"]["action"] != "rollback_rehearsal" or stop["payload"]["action"] != "stop_rehearsal":
        raise ContractError("synthetic_release_rollback_failed")
    return {"selection": choice, "rollback": rollback, "stop": stop}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 200:
        parser.error("--repeats must be between 1 and 200")
    durations = []
    for _ in range(args.repeats):
        start = perf_counter_ns()
        latest = {device: demo(device) for device in ("cpu", "gpu")}
        durations.append((perf_counter_ns() - start) // 1_000)
    sorted_us = sorted(durations)
    print(json.dumps({"cells": latest, "implementation_elapsed_us": {
        "repeats": len(durations), "p95": sorted_us[(95 * len(sorted_us) + 99) // 100 - 1],
    }}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
