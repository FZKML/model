"""Two invented models on an invented host, with everything a pilot plan needs. No file here contains a model.

  python3 tests/pilot_support.py preflight    print the report when nothing is missing
  python3 tests/pilot_support.py missing      print it when nothing was collected yet
  python3 tests/pilot_support.py rehearse     print a rehearsal with recorded answers
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    ROOT = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(ROOT / name) for name in ("tools", "src", "tests")]
    import offline

    offline.install()

import capacity_support
from candidate_support import SEEN, hub
from capacity_support import cell
from fzkml_common import Record, canonical, seal, sha256
from model_manifest import build_digest, model_candidate, weights_digest
from model_manifest.pilot import ACTION, Arm, Material, pilot_plan, pinned, preflight, workload_digest
from model_manifest.runner import Answered, Counted, RecordedRunner, Recording, Rehearsal, Served, rehearse
from model_support import BUILDER, ModelWorld, ref
from rights_support import READER
from source_support import artifact, subject
from support import digest
from trust_support import T0, T1

FILES = {
    "LICENSE": ("license", "text"), "README.md": ("model_card", "markdown"), "chat_template.jinja": ("chat_template", "text"),
    "config.json": ("config", "json"), "engine.img": ("runtime", "runtime_image"), "model.safetensors": ("weights", "safetensors"),
    "provenance.json": ("provenance", "in_toto_json"), "quantizer.tar": ("quantizer", "source_archive"), "sbom.json": ("sbom", "spdx_json"),
    "tokenizer.json": ("tokenizer", "json"), "tokenizer_config.json": ("tokenizer_config", "json"),
}
OURS = {"engine.img", "provenance.json", "quantizer.tar", "sbom.json"}
OWN = {"model.safetensors", "tokenizer.json"}
"""Files that differ between the two models. The rest is the same file twice."""
SECRET = "PRIVATE-ANSWER-MARKER"
SIZE = {"context_tokens": 2048, "sequences": 2, "batch_tokens": 512}
SOON = "2030-02-01T00:00:00Z"


def lock(runtime: str, **changes: Any) -> bytes:
    packages = [{"name": name, "version": "1.2.0", "digest": digest(mark)} for name, mark in (("alpha", "1"), ("beta", "2"))]
    return canonical({"runtime": runtime, "packages": packages, **changes})


class PilotWorld(ModelWorld):
    def __init__(self) -> None:
        super().__init__()
        self.identities: dict[str, Record] = {}
        self.host = capacity_support.host()
        self.passage = self.add(artifact(b"synthetic passage", "passage"))
        self.collected = {"generalist": self.collect("general"), "coding": self.collect("coder", quantized=True)}
        self.asked = {role: [self.request(role, number) for number in (1, 2)] for role in self.collected}
        self.plan = self.planned()
        self.material = Material(
            arms=self.collected, host=self.host, host_approval=self.approve(), rights=self.allow(), review=self.reviewed(),
            permission=self.permit(),
        )

    # One model

    def part(self, model: str, name: str, content: bytes | None = None) -> dict[str, Any]:
        role, format = FILES[name]
        owner = model if name in OWN else "shared"
        content = content or (b"synthetic engine" if name == "engine.img" else f"synthetic {owner} {name}".encode())
        source = artifact(content, f"{owner}-{name}", "r" + sha256(content)[7:15], artifact_class="model")
        if subject(source) not in self.identities:
            self.identities[subject(source)] = self.add(source)
        self.documents[sha256(content)] = content
        return {
            "name": name, "role": role, "identity": subject(source), "format": format, "shard": {"index": 1, "count": 1} if role == "weights" else None,
            "artifact_digest": sha256(content), "size": len(content), "license": {"expression": "Apache-2.0", "evidence_digest": digest("f")},
        }

    def body(self, model: str, **changes: Any) -> dict[str, Any]:
        return self.bind({
            "schema_version": "1.1.0", "name": f"synthetic/{model}", "components": [self.part(model, name) for name in sorted(FILES) if name != "quantizer.tar"],
            "compatibility": {"config_vocabulary_size": 64, "tokenizer_vocabulary_size": 60}, "quantization": None, "adapters": [], "base_model": None,
            "datasets": [], "training_data_disclosure": "unknown", "loads_repository_code": False, "builder": BUILDER, **changes,
        })

    def collect(self, model: str, quantized: bool = False) -> Arm:
        body = self.body(model)
        published = {name: self.documents[item["artifact_digest"]] for item in body["components"] if (name := item["name"]) not in OURS}
        candidate = model_candidate(hub(published, id=f"synthetic/{model}", sha=sha256(model.encode())[7:47]), observed_at=SEEN)
        if quantized:
            base = self.manifest(body, f"{model}-base")
            parts = {item["name"]: item for item in body["components"]}
            parts["model.safetensors"] = self.part(model, "model.safetensors", b"small weights")
            parts["quantizer.tar"] = self.part(model, "quantizer.tar")
            body = self.bind({**body, "components": [parts[name] for name in sorted(parts)], "base_model": ref(base), "quantization": {
                "scheme": "int8", "bits": 8, "parameters_digest": digest("1"), "quantizer": "quantizer.tar", "source_weights_digest": weights_digest(body),
            }})
        manifest = self.manifest(body, model)
        return Arm(manifest, self.attest(manifest), candidate, self.layout(body))

    def layout(self, body: dict[str, Any], **changes: Any) -> Record:
        runtime = next(item["artifact_digest"] for item in body["components"] if item["role"] == "runtime")
        return capacity_support.layout(**{
            "build": build_digest(body), "runtime": runtime, "precision": "int8" if body["quantization"] else "f16", **changes,
        })

    # The plan and what people say about it

    def locked(self) -> tuple[str, bytes]:
        runtime = sha256(b"synthetic engine")
        content = lock(runtime)
        self.documents[sha256(content)] = content
        return runtime, content

    def request(self, role: str, number: int, **changes: Any) -> Record:
        """In the format of the gateway (#19), so that #158 can hand over the same records."""
        return seal(
            kind="inference.request", subject_id=f"synthetic:pilot:{number}", purpose="synthetic_test", actor={"id": READER, "role": "capability_holder"},
            policy_epoch=0, created_at=T0, payload={
                "schema_version": "1.0.0", "profile": {"id": f"synthetic:profile:{role}", "digest": digest("3")}, "messages_digest": sha256(b"%d" % number),
                "messages": 1, "data_class": "internal", "sources": [subject(self.passage)], "tools": [], "response": None, "max_output_tokens": 16,
                "sampling": {"temperature_milli": 0, "seed": 7}, "redaction": None, "nonce": sha256(f"{role}{number}".encode())[7:39], **changes,
            },
        )

    def arm(self, role: str, **changes: Any) -> dict[str, Any]:
        given = self.collected[role]
        assert given.manifest and given.candidate and given.layout
        return {"role": role, **pinned(given.manifest, given.candidate, given.layout, self.locked()[1], **SIZE), **changes}

    def planned(self, **changes: Any) -> Record:
        return pilot_plan("synthetic", {
            "proposer": "worker:agent", "principal": READER, "arms": [self.arm(role) for role in ("coding", "generalist")],
            "host": self.host["envelope"]["digest"], "workload": workload_digest(self.asked["coding"]), "prompts": 2, "sources": [subject(self.passage)],
            "budget": {"max_output_tokens": 16, "seconds_per_answer": 60, "cost_microunits": 1000}, "starts": {"cold": 1, "warm": 2},
            "expires_at": SOON, **changes,
        }, created_at=T0, policy_epoch=self.store.epoch)

    def approve(self, by: str = "owner", **changes: Any) -> Any:
        runtime, content = self.locked()
        return self.say(by, "model.pilot_host", "policy_owner", {
            "host": self.host["envelope"]["digest"], "qualification": digest("4"), "engines": [{"runtime": runtime, "engine_lock": sha256(content)}],
            "expires_at": SOON, **changes,
        })

    def permit(self, by: str = "owner", **changes: Any) -> Any:
        return self.say(by, "model.pilot_permission", "policy_owner", {
            "plan": ref(self.plan), "mode": "rehearsal", "nonce": "0" * 32, "expires_at": SOON, **changes,
        })

    def reviewed(self, by: str = "reviewer", **changes: Any) -> Any:
        return self.review(by, action=ACTION, **{"resource": ref(self.plan), "expires_at": SOON, **changes})

    def allow(self) -> dict[tuple[str, str], Record]:
        """A signed decision for each file, because the engine looks at a whole decision again for every use."""
        found = {}
        for operation, sources in (("storage", list(self.identities.values())), ("rag", [self.passage])):
            for number, source in enumerate(sources):
                self.grant(source, f"{operation}-{number}", operations=[operation])
                found[subject(source), operation] = self.decided(operation, [source])
        return found

    def decided(self, operation: str, sources: Sequence[Record]) -> Record:
        decision = self.verifier.engine.decide(self.ask(*sources, operation=operation), T1)
        assert decision["payload"]["allowed"], decision["payload"]["reason"]
        return decision

    def ask_more(self, prompts: int) -> None:
        self.asked = {role: [self.request(role, number) for number in range(1, prompts + 1)] for role in self.collected}
        self.replan(prompts=prompts, workload=workload_digest(self.asked["coding"]))

    def replan(self, **changes: Any) -> None:
        """Another plan, with the review and permission that belong to it."""
        self.plan = self.planned(**changes)
        self.material = replace(self.material, review=self.reviewed(), permission=self.permit())

    def look(self, now: str = T1, **changes: Any) -> Record:
        return preflight(self.plan, replace(self.material, **changes), self.verifier, now)

    # The rehearsal

    def served(self, role: str, **changes: Any) -> Served:
        arm = next(item for item in self.plan["payload"]["arms"] if item["role"] == role)
        names = ("build", "tokenizer", "template", "runtime", "engine_lock")
        return replace(Served(**{name: arm[name] for name in names}, host=self.plan["payload"]["host"]), **changes)

    def recorded(self, role: str = "", *instead: Recording, **loaded: Any) -> RecordedRunner:
        """Good recordings for everything, except those given for the first prompts of one arm."""
        recordings = {
            (name, item["envelope"]["digest"]): instead[at] if name == role and at < len(instead) else self.good(name)
            for name, items in self.asked.items() for at, item in enumerate(items)
        }
        return RecordedRunner({name: loaded.get(name, self.served(name)) for name in self.asked}, recordings)

    def good(self, role: str, **changes: Any) -> Recording:
        served = self.served(role)
        return Recording(Counted(served, 10), replace(Answered(served, "stop", f"{SECRET} {role}", 10, 5), **changes))

    def go(self, runner: Any = None, now: str = T1, **changes: Any) -> Rehearsal:
        return rehearse(self.plan, replace(self.material, **changes), self.verifier, runner or self.recorded(), self.asked, now)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("preflight", "missing", "rehearse"))
    what, world = parser.parse_args().what, PilotWorld()
    if what == "rehearse":
        record = world.go().record
    else:
        record = world.look() if what == "preflight" else preflight(world.plan, Material(), world.verifier, T1)
    sys.stdout.write(canonical(record).decode() + "\n")
    world.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
