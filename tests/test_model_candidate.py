"""Candidates from public metadata, and settings files that change an output (#11)."""

import json
from typing import Any

from candidate_support import CONTENT, SEEN, hub, index
from fzkml_common import sha256, verify
from model_manifest import (
    build_digest, check_bytes, differences, gaps, model_candidate, package_candidate, part_name, same_files,
)
from model_support import ROLES, ModelWorld
from support import ContractTest, copy, digest


class Candidate(ContractTest):
    def setUp(self) -> None:
        self.record = model_candidate(hub(), observed_at=SEEN)
        self.files = {item["path"]: item for item in self.record["payload"]["files"]}

    def test_it_names_one_revision_and_decides_nothing(self) -> None:
        record = verify(self.record)
        self.assertEqual(record["payload"]["status"], "CANDIDATE")
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(record["envelope"]["subject"]["id"], f"candidate:huggingface.co/synthetic/tiny@{'a' * 40}")
        self.assertEqual(record["payload"]["metadata_digest"], sha256(hub()))
        for moving in ("main", "a" * 39, "A" * 40, "a" * 40 + "\n"):
            self.refused("moving_reference", model_candidate, hub(sha=moving), observed_at=SEEN)

    def test_parts(self) -> None:
        self.assertEqual({path: item["role"] for path, item in self.files.items()}, {
            ".gitattributes": None, "1_Pooling/config.json": "module_config", "LICENSE": "license", "README.md": "model_card",
            "config.json": "config", "model.safetensors": "weights", "parser.py": None, "tokenizer.json": "tokenizer",
            "tokenizer_config.json": "tokenizer_config",
        })
        self.assertIsNone(self.files["config.json"]["sha256"])
        self.assertIsNone(self.files["model.safetensors"]["git_blob"])

    def test_nothing_outside_the_list_gets_a_part(self) -> None:
        names = ("pytorch_model.bin", "model.gguf", "onnx/model.safetensors", "sub/config.json", "modules.json.bak", "tokenizer.model")
        found = model_candidate(hub(dict.fromkeys(names, b"x")), observed_at=SEEN)
        self.assertEqual({item["role"] for item in found["payload"]["files"]}, {None})

    def test_gaps(self) -> None:
        always = {"acquisition_not_approved", "attestation_missing", "license_not_reviewed", "rights_not_decided", "training_data_unknown",
                  "provenance_missing", "runtime_missing", "sbom_missing"}
        self.assertEqual(set(gaps(self.record)), always | {"digest_unknown", "files_left_out"})
        few = {name: CONTENT[name] for name in ("README.md", "model.safetensors")}
        for expected, page in (
            ({"digest_unknown", "config_missing", "tokenizer_missing", "license_missing"}, hub(few)),
            ({"digest_unknown", "files_left_out", "license_not_stated"}, hub(cardData=None)),
            ({"digest_unknown", "files_left_out", "access_restricted"}, hub(gated="manual")),
            ({"digest_unknown", "files_left_out", "size_unknown"}, hub(safetensors=None)),
            ({"digest_unknown", "files_left_out", "base_manifest_missing"}, hub(cardData={"license": "mit", "base_model": "synthetic/base"})),
            ({"digest_unknown", "files_left_out", "runs_own_code"}, hub(config={"auto_map": {"AutoModel": "x.Tiny"}})),
        ):
            self.assertEqual(set(gaps(model_candidate(page, observed_at=SEEN))), always | expected)

    def test_a_package(self) -> None:
        record = package_candidate(index(), observed_at=SEEN)
        self.assertEqual([item["path"] for item in record["payload"]["files"]], ["tinyserve-1.2.0.tar.gz"])  # The other was withdrawn.
        self.assertEqual(record["payload"]["depends_on"], ["numpy>=1.0"])
        self.assertEqual(set(gaps(record)), {"acquisition_not_approved", "attestation_missing", "dependencies_not_locked",
                                             "license_not_reviewed", "rights_not_decided", "runs_own_code"})
        bare = package_candidate(json.dumps({**json.loads(index(requires_dist=None, license_expression=None)), "urls": []}).encode(), observed_at=SEEN)
        self.assertLessEqual({"license_not_stated", "no_files"}, set(gaps(bare)))
        self.assertNotIn("dependencies_not_locked", gaps(bare))

    def test_unreadable_pages(self) -> None:
        for page in (b"", b"[]", b"<html>", b"[" * 100_000, b"{}", hub(siblings=None), hub(siblings=[{"rfilename": "a"}]), hub(sha=5)):
            self.refused("unreadable_metadata", model_candidate, page, observed_at=SEEN)
        for page in (b"{}", index().replace(b'"digests"', b'"digest"')):
            self.refused("unreadable_metadata", package_candidate, page, observed_at=SEEN)
        world = ModelWorld()
        self.addCleanup(world.close)
        self.refused("wrong_record_kind", gaps, world.manifest())

    def test_bytes_that_arrive_later(self) -> None:
        for path, data in CONTENT.items():
            self.assertEqual(check_bytes(self.record, path, data), sha256(data))
            self.refused("not_the_candidate", check_bytes, self.record, path, data + b"!")
            changed = bytes([data[0] ^ 1]) + data[1:]
            self.refused("not_the_candidate", check_bytes, self.record, path, changed)
        self.refused("not_listed", check_bytes, self.record, "other.json", b"{}")


class SameFiles(ContractTest):
    def setUp(self) -> None:
        self.record = model_candidate(hub(), observed_at=SEEN)
        self.manifest: dict[str, Any] = {"quantization": None, "adapters": [], "components": [
            {"name": part_name(item["path"]), "role": item["role"], "format": item["format"], "size": item["size"],
             "artifact_digest": sha256(CONTENT[item["path"]])}
            for item in self.record["payload"]["files"] if item["role"]
        ] + [{"name": "server.tar", "role": "runtime", "format": "source_archive", "size": 1, "artifact_digest": digest("1")}]}

    def edited(self, name: str, **changes: Any) -> dict[str, Any]:
        made = copy(self.manifest)
        for item in made["components"]:
            if item["name"] == name:
                item.update(changes)
        return made  # type: ignore[no-any-return]

    def test_exactly_the_candidate(self) -> None:
        same_files(self.record, self.manifest)
        self.assertIn("1_Pooling--config.json", {item["name"] for item in self.manifest["components"]})

    def test_anything_else(self) -> None:
        dropped, added = copy(self.manifest), copy(self.manifest)
        dropped["components"] = [item for item in dropped["components"] if item["role"] != "tokenizer_config"]
        added["components"].append({**added["components"][0], "name": "chat_template.jinja", "role": "chat_template", "format": "text"})
        for wrong in (
            dropped, added, self.edited("model.safetensors", artifact_digest=digest("2")), self.edited("config.json", size=3),
            self.edited("tokenizer.json", format="sentencepiece"), self.edited("README.md", role="license"),
        ):
            self.refused("not_the_candidate", same_files, self.record, wrong)
        self.refused("converted_build", same_files, self.record, {**self.manifest, "quantization": {"bits": 4}})
        self.refused("converted_build", same_files, self.record, {**self.manifest, "adapters": [{}]})


class Settings(ContractTest):
    """Files that change what a model gives, and had no place in a manifest before 1.1.0."""

    def setUp(self) -> None:
        self.world = ModelWorld()
        self.addCleanup(self.world.close)
        self.old = self.world.payload()

    def with_file(self, name: str, role: str, content: bytes = b"{}", format: str = "json") -> dict[str, Any]:
        ROLES[name] = (role, format)
        self.addCleanup(ROLES.pop, name, None)
        made: dict[str, Any] = {**copy(self.old), "schema_version": "1.1.0"}
        made["components"] = sorted([*made["components"], self.world.component(name, content)], key=lambda item: item["name"])
        return made

    def test_they_are_part_of_the_build(self) -> None:
        builds = [self.old]
        for name, role, content, part in (
            ("tokenizer_config.json", "tokenizer_config", b"{}", "settings"), ("tokenizer_config.json", "tokenizer_config", b'{"a": 1}', "settings"),
            ("1_Pooling--config.json", "module_config", b"{}", "modules"), ("1_Pooling--config.json", "module_config", b'{"a": 1}', "modules"),
            ("2_Dense--config.json", "module_config", b"{}", "modules"),
        ):
            made = self.with_file(name, role, content)
            self.world.check(made)
            self.assertEqual((differences(self.old, made), differences(made, self.old)), ([part], [part]))
            builds.append(made)
        self.assertEqual(len({build_digest(item) for item in builds}), len(builds))

    def test_a_build_without_them_keeps_its_digest(self) -> None:
        newer = {**copy(self.old), "schema_version": "1.1.0"}
        self.world.check(newer)
        self.assertEqual(build_digest(newer), build_digest(self.old))
        self.assertEqual(build_digest(self.old), "sha256:06bdad1fd6adbd2fbbec8d71411b86a40c6706feac09386ddc968d37f562e0a1")

    def test_limits(self) -> None:
        made = self.with_file("tokenizer_config.json", "tokenizer_config")
        self.refused("schema_violation", self.world.check, {**made, "schema_version": "1.0.0"})
        self.refused("prohibited_format", self.world.check, self.with_file("a_config.txt", "module_config", format="text"))
        second = copy(self.with_file("tokenizer_config2.json", "tokenizer_config"))
        second["components"] = sorted([*second["components"], self.world.component("tokenizer_config.json", b"[]")], key=lambda item: item["name"])
        self.refused("duplicate_component", self.world.check, second)
