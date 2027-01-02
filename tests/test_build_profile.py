"""Model build metadata and inherited component closure with no artifact acquisition."""

from dataclasses import replace

from fzkml_common import canonical, sha256
from model_manifest import model_candidate
from model_manifest.verify import Evidence
from model_manifest.build_profile import RuntimePin, _architecture, _check_template, describe_build
from model_support import BUILDER, ModelWorld, ref
from source_support import artifact, subject
from support import ContractTest, copy, digest
from trust_support import T0, T1

REVISION = "a" * 40
FORMAT = {
    "README.md": ("model_card", "markdown"), "LICENSE": ("license", "text"),
    "config.json": ("config", "json"), "chat_template.jinja": ("chat_template", "text"),
    "model.safetensors": ("weights", "safetensors"), "tokenizer.json": ("tokenizer", "json"),
}


class Templates(ContractTest):
    def ingredients(self, **by_role):
        documents = {}
        roles = {}
        for role, data in by_role.items():
            digest = sha256(data)
            documents[digest] = data
            roles[role] = {"artifact_digest": digest}
        return roles, Evidence(documents=documents)

    def test_exact_standalone_and_embedded_templates(self):
        template = "synthetic {{ messages }}"
        settings = canonical({"chat_template": template})
        for case in (
            {"chat_template": template.encode()},
            {"tokenizer_config": settings},
            {"tokenizer_config": settings, "chat_template": template.encode()},
        ):
            with self.subTest(roles=list(case)):
                _check_template(*self.ingredients(**case))

    def test_missing_ambiguous_and_invalid_templates(self):
        for reason, case in (
            ("template_missing", {"tokenizer_config": b"{}"}),
            ("template_invalid", {"tokenizer_config": b'{"chat_template":["many"]}'}),
            ("template_invalid", {"tokenizer_config": b'{"chat_template":"x","chat_template":"y"}'}),
            ("template_invalid", {"chat_template": b"\xff"}),
            ("template_invalid", {"chat_template": b"\n"}),
            ("template_mismatch", {"tokenizer_config": b'{"chat_template":"x"}', "chat_template": b"y"}),
        ):
            with self.subTest(reason=reason, roles=list(case)):
                self.refused(reason, _check_template, *self.ingredients(**case))


class BuildProfile(ContractTest):
    def setUp(self):
        self.world = ModelWorld()
        self.addCleanup(self.world.close)
        body, files = [], []
        for name, (role, fmt) in sorted(FORMAT.items()):
            content = (b'{"model_type":"synthetic_arch","max_position_embeddings":4096,"rope_theta":10000.0}'
                       if role == "config" else f"synthetic {name}".encode())
            registered = self.world.add(artifact(content, name, REVISION, artifact_class="model"))
            found = registered["payload"]["artifact"]
            self.world.documents[found["digest"]] = content
            body.append({
                "name": name, "role": role, "format": fmt, "size": len(content), "identity": subject(registered),
                "artifact_digest": found["digest"], "shard": {"index": 1, "count": 1} if role == "weights" else None,
                "license": {"expression": "Apache-2.0", "evidence_digest": digest("a")},
            })
            files.append({"rfilename": name, "size": len(content), "lfs": {"sha256": found["digest"].split(":")[1]}})
        self.nomination = model_candidate(canonical({
            "id": "synthetic/profile", "sha": REVISION, "gated": False, "cardData": {"license": "apache-2.0"},
            "siblings": files, "safetensors": {"total": 16, "parameters": {"BF16": 16}},
        }), observed_at=T0)
        body.extend([self.world.component(name) for name in ("provenance.json", "sbom.json")])
        runtime_bytes = b"synthetic runtime image"
        runtime_source = self.world.add(artifact(runtime_bytes, "runtime.img", REVISION, artifact_class="model"))
        body.append({
            "name": "runtime.img", "role": "runtime", "format": "runtime_image", "size": len(runtime_bytes),
            "identity": subject(runtime_source), "artifact_digest": sha256(runtime_bytes), "shard": None,
            "license": {"expression": "Apache-2.0", "evidence_digest": digest("a")},
        })
        self.payload = self.world.bind({
            "schema_version": "1.1.0", "name": "synthetic/profile", "builder": BUILDER,
            "components": sorted(body, key=lambda row: row["name"]), "quantization": None, "adapters": [],
            "compatibility": {"config_vocabulary_size": 16, "tokenizer_vocabulary_size": 14}, "base_model": None,
            "datasets": [], "training_data_disclosure": "complete", "loads_repository_code": False,
        })
        runtime = next(row for row in body if row["role"] == "runtime")
        runtime_revision = self.world.engine.registry.require(runtime["identity"])["payload"]["revision"]
        self.dependencies = [{"name": "fixture/engine-lib", "revision": "1.0.1", "digest": digest("b"), "license": "MIT"}]
        lock = self.lock(self.dependencies)
        self.runtime = RuntimePin("vllm", runtime_revision, lock, "linux", "cuda", 4096, 2048)

    def test_profile_requires_the_template_bytes(self):
        template = next(row for row in self.payload["components"] if row["role"] == "chat_template")
        del self.world.documents[template["artifact_digest"]]
        self.refused("candidate_bytes_missing", self.profile)

    def lock(self, rows):
        data = canonical(rows)
        key = sha256(data)
        self.world.documents[key] = data
        return key

    def profile(self, payload=None, runtime=None):
        manifest = self.world.manifest(payload or self.payload, "profile")
        return describe_build(
            self.nomination, manifest, self.world.attest(manifest), runtime or self.runtime, self.world.verifier, now=T1,
        )

    def test_exact_pins_and_requirements_are_deterministic(self):
        profile = self.profile()
        self.assertEqual(profile, self.profile())
        facts = profile["payload"]
        self.assertFalse(facts["authorizes_run"])
        self.assertEqual(facts["publisher_parameter_count"], 16)
        self.assertEqual(facts["context_tokens"], 4096)
        self.assertEqual(facts["architecture"], "synthetic_arch")
        self.assertEqual(facts["runtime"]["dependencies"], self.dependencies)
        self.assertEqual(facts["source"]["revision"], REVISION)

    def test_runtime_and_dependency_locks_cannot_drift(self):
        for reason, changes in (
            ("runtime_revision_mismatch", {"revision": "different"}),
            ("dependency_lock_missing", {"dependency_lock": digest("e")}),
            ("dependency_lock_invalid", {"dependency_lock": self.lock(self.dependencies * 2)}),
            ("runtime_license_missing", {"dependency_lock": self.lock([{**self.dependencies[0], "license": "NOASSERTION"}])}),
        ):
            with self.subTest(reason=reason):
                self.refused(reason, self.profile, runtime=replace(self.runtime, **changes))

    def test_template_tokenizer_or_weights_cannot_be_substituted(self):
        for name in ("chat_template.jinja", "tokenizer.json", "model.safetensors"):
            edited = copy(self.payload)
            row = next(item for item in edited["components"] if item["name"] == name)
            source = self.world.add(artifact(b"a different fixture", name, "b" * 40, artifact_class="model"))
            stored = source["payload"]["artifact"]
            row.update(identity=subject(source), artifact_digest=stored["digest"], size=stored["size"])
            self.refused("not_the_candidate", self.profile, self.world.bind(edited))

    def test_config_cannot_relabel_quantized_weights_as_an_original_build(self):
        config = {"model_type": "synthetic_arch", "max_position_embeddings": 4096}
        for key in ("quantization_config", "compression_config"):
            with self.subTest(key=key):
                self.refused("converted_build", _architecture, canonical({**config, key: {"bits": 4}}))
                self.assertEqual(_architecture(canonical({**config, key: None})), ("synthetic_arch", 4096))

    def test_base_artifacts_need_live_identity_and_storage_rights(self):
        base_facts = self.world.payload()
        base = self.world.manifest(base_facts, "profile-base")
        leaf = self.world.manifest({**self.payload, "base_model": ref(base)}, "profile-child")
        base_artifact = next(part for part in base_facts["components"] if part["role"] == "runtime")
        wanted = (base_artifact["identity"], "storage")
        self.assertIn(wanted, self.world.verifier.required_rights(leaf))
        self.world.verifier.manifest(leaf, self.world.attest(leaf), T1)

        base_facts = copy(base_facts)
        base_facts["components"][0]["artifact_digest"] = digest("e")
        invalid = self.world.manifest(base_facts, "invalid-base")
        child = self.world.manifest({**self.payload, "base_model": ref(invalid)}, "invalid-child")
        self.refused("component_mismatch", self.world.verifier.manifest, child, self.world.attest(child), T1)
