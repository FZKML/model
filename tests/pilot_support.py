"""Invented local pilot records. There are no models, endpoints or real rights in this world."""

from fzkml_common import canonical, sha256
from gateway.provider import Identity, Reply
from model_manifest import build_digest, component_digest, model_candidate, tokenizer_digest
from model_manifest.pilot import EngineLock, Material, ReplayBudget
from model_manifest.runtime_replay import End, Frame, Recording, Workload
from model_support import BUILDER, ModelWorld, use
from rights_support import READER
from source_support import artifact, subject
from support import digest
from trust_support import LATER, T0, T1

from capacity_support import host, layout

COMMIT = "e" * 40


def material_for(world: ModelWorld, route: str):
    published = {
        "LICENSE": ("license", "text"),
        "README.md": ("model_card", "markdown"),
        "chat_template.jinja": ("chat_template", "text"),
        "config.json": ("config", "json"),
        "model.safetensors": ("weights", "safetensors"),
        "tokenizer.json": ("tokenizer", "json"),
    }
    additional = {
        "provenance.json": ("provenance", "in_toto_json"),
        "runtime.img": ("runtime", "runtime_image"),
        "sbom.json": ("sbom", "spdx_json"),
    }
    files, components, sources = [], [], {}
    for filename, (role, fmt) in sorted((published | additional).items()):
        data = f"synthetic {route} {filename}".encode()
        source = world.add(artifact(data, filename, COMMIT, artifact_class="model"))
        identity = subject(source)
        sources[identity] = source
        stored = source["payload"]["artifact"]
        components.append({
            "name": filename, "role": role, "identity": identity, "format": fmt,
            "shard": {"index": 1, "count": 1} if role == "weights" else None,
            "artifact_digest": stored["digest"], "size": stored["size"],
            "license": {"expression": "Apache-2.0", "evidence_digest": digest("f")},
        })
        if filename in published:
            files.append({"rfilename": filename, "size": stored["size"], "lfs": {"sha256": stored["digest"].split(":")[1]}})
    metadata = {
        "id": f"synthetic/{route}", "sha": COMMIT, "gated": False, "cardData": {"license": "apache-2.0"},
        "siblings": files, "safetensors": {"total": 16, "parameters": {"BF16": 16}},
    }
    nomination = model_candidate(canonical(metadata), observed_at=T0)
    evaluation = world.dataset(f"{route}-eval", main=(f"isolated {route} set",))
    model = world.bind({
        "schema_version": "1.1.0", "name": f"synthetic/{route}", "components": components,
        "compatibility": {"config_vocabulary_size": 64, "tokenizer_vocabulary_size": 60},
        "quantization": None, "adapters": [], "base_model": None,
        "datasets": [use(evaluation, "evaluation", "main")], "training_data_disclosure": "complete",
        "loads_repository_code": False, "builder": BUILDER,
    })
    manifest = world.manifest(model, route)
    split = evaluation["payload"]["splits"][0]
    sources[split["identity"]] = world.engine.registry.require(split["identity"])
    decisions = {}
    for index, (identity, source) in enumerate(sorted(sources.items())):
        world.grant(source, f"{route}-{index}", operations=["storage"])
        request = world.ask(source, operation="storage")
        decisions[(identity, "storage")] = world.engine.decide(request, T0)
    runtime = next(component["artifact_digest"] for component in components if component["role"] == "runtime")
    lock_contents = b"synthetic pinned runtime dependencies"
    lock = sha256(lock_contents)
    world.documents[lock] = lock_contents
    engine = EngineLock("script", COMMIT, runtime, lock, 2048, 512, 1, "bf16", ReplayBudget(30, 200, 2048))
    expected = Identity(
        route, "offline", engine.backend, engine.revision, f"synthetic-{route}", build_digest(model),
        tokenizer_digest(model), component_digest(model, ("chat_template", "tokenizer_config")), engine.context_tokens,
    )
    fit = layout(build=expected.build_digest, runtime=runtime, precision=engine.precision)
    evidence = Material(
        manifest, world.attest(manifest), world.qualify(manifest, evaluation), decisions, READER, world.verifier, engine,
        host(), fit, expected, LATER,
    )
    return nomination, evidence, metadata


def recorded(material: Material) -> Reply:
    return Reply(material.expected, "stop", "synthetic secret that should not enter the report", (), 31, 7)


def runtime_recording(expected, *, warm=False, cancel=False):
    request = digest("a")
    workload = Workload(request, 8, 200, 30, warm=warm, cancel_after_chunks=1 if cancel else None)
    chunks = (Frame(expected, 9, request, 2, "synthetic_private_chunk"),)
    if not cancel:
        chunks += (Frame(expected, 12, request, 3),)
    script = Recording(
        Frame(expected, 10), Frame(expected, 6, request, 31), chunks,
        End(Frame(expected, 8, request), "cancelled" if cancel else "stop", 31, 2 if cancel else 5, 10),
        Frame(expected, 5), Frame(expected, 7, request) if warm else None,
    )
    return workload, script
