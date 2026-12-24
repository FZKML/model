"""Component closure, data separation and non-transferable qualification (#11)."""

import json
from typing import Any

from model_manifest import build_digest, check_header, check_name, differences
from model_support import INDEX, ModelWorld, hashes, ref, use
from source_support import artifact
from support import ContractTest, copy, digest
from trust_support import T1


class Model(ContractTest):
    def setUp(self) -> None:
        self.world = ModelWorld()
        self.addCleanup(self.world.close)
        self.payload = self.world.payload()

    def rejects(self, code: str, payload: dict[str, Any]) -> None:
        self.refused(code, self.world.check, payload)

    def without(self, *names: str) -> dict[str, Any]:
        payload: dict[str, Any] = copy(self.payload)
        payload["components"] = [c for c in payload["components"] if c["name"] not in names]
        return payload

    def edited(self, name: str, **changes: Any) -> dict[str, Any]:
        payload: dict[str, Any] = copy(self.payload)
        for item in payload["components"]:
            if item["name"] == name:
                item.update(changes)
        return payload


class Components(Model):
    def test_complete_manifest(self) -> None:
        self.world.check(self.payload)

    def test_missing_and_duplicate_components(self) -> None:
        for name in ("card.md", "config.json", "licence.txt", "provenance.json", "runtime.img",
                     "sbom.json", "tokenizer.json", "weights.index.json"):
            with self.subTest(name):
                self.rejects("missing_component", self.without(name))
        self.rejects("duplicate_component", self.edited("vocab.json", role="merges", format="text"))
        self.rejects("unsorted_set", {**self.payload, "components": self.payload["components"][::-1]})

    def test_missing_shard(self) -> None:
        self.rejects("missing_shard", self.without("weights-2.safetensors"))
        # Renumbering to hide the gap still disagrees with the publisher's index.
        hidden = self.without("weights-2.safetensors")
        for item in hidden["components"]:
            if item["role"] == "weights":
                item["shard"] = {"index": 1, "count": 1}
        self.rejects("missing_shard", self.world.bind(hidden))
        self.rejects("duplicate_shard", self.edited("weights-2.safetensors", shard={"index": 1, "count": 2}))
        self.rejects("inconsistent_shards", self.edited("weights-2.safetensors", shard={"index": 2, "count": 3}))
        self.rejects("unexpected_shard", self.edited("weights-2.safetensors", shard=None))

    def test_one_file_cannot_fill_two_shards(self) -> None:
        payload = copy(self.payload)
        first, second = (c for c in payload["components"] if c["role"] == "weights")
        second.update({k: first[k] for k in ("identity", "artifact_digest", "size")})
        self.rejects("duplicate_shard", payload)

    def test_shard_number_in_the_file_name(self) -> None:
        payload = self.without("weights-2.safetensors", "weights.index.json")
        item = payload["components"][-1]
        item["shard"] = {"index": 1, "count": 1}
        item["name"] = "weights-00001-of-00001.safetensors"
        self.world.check(self.world.bind(payload))
        item["name"] = "weights-00001-of-00003.safetensors"
        self.rejects("inconsistent_shards", self.world.bind(payload))

    def test_remapped_tensors_are_another_build(self) -> None:
        swapped = INDEX.replace(b"weights-1", b"weights-x").replace(b"weights-2", b"weights-1")
        changed = self.world.swap(self.payload, "weights.index.json", swapped.replace(b"weights-x", b"weights-2"))
        self.assertIn("weights", differences(self.payload, changed))
        self.rejects("adapter_base_mismatch", changed)

    def test_shard_index(self) -> None:
        for content, code in (
            (json.dumps({"weight_map": {"a": "weights-1.safetensors"}}).encode(), "missing_shard"),
            (INDEX.replace(b'"b"', b'"a"'), "duplicate_key"),
            (b"[]", "malformed_index"),
        ):
            with self.subTest(code):
                self.rejects(code, self.world.swap(self.payload, "weights.index.json", content))
        self.world.documents.clear()
        self.rejects("index_missing", self.payload)

    def test_swapped_tokenizer(self) -> None:
        for name in ("tokenizer.json", "vocab.json", "merges.txt"):
            with self.subTest(name):
                self.rejects("tokenizer_mismatch", self.world.swap(self.payload, name, b"other"))
        too_large = copy(self.payload)
        too_large["compatibility"]["tokenizer_vocabulary_size"] = 65
        self.rejects("tokenizer_mismatch", too_large)
        self.rejects("config_mismatch", self.world.swap(self.payload, "config.json", b"other"))

    def test_adapter_base(self) -> None:
        for part in ("weights_digest", "config_digest", "tokenizer_digest"):
            wrong = copy(self.payload)
            wrong["adapters"][0]["base"][part] = digest("0")
            self.rejects("adapter_base_mismatch", wrong)
        changed_base = self.world.swap(self.payload, "weights-1.safetensors", b"retrained")
        self.rejects("adapter_base_mismatch", changed_base)
        self.rejects("adapter_not_declared", {**self.payload, "adapters": []})

    def test_quantization(self) -> None:
        self.rejects("quantizer_mismatch", {**self.payload, "quantization": None})
        missing = self.world.manifest(self.without("quantizer.tar"))
        self.refused("quantizer_mismatch", self.world.verifier.manifest, missing, None, T1)

    def test_components_must_be_known_and_exact(self) -> None:
        self.rejects("component_mismatch", self.edited("card.md", artifact_digest=digest("0")))
        self.rejects("component_mismatch", self.edited("card.md", size=1))
        self.rejects("unknown_identity", self.edited("card.md", identity="source:git_blob:" + "0" * 64))
        item = next(c for c in self.payload["components"] if c["name"] == "card.md")
        revision = self.world.store.records.head("source.identity", item["identity"])["payload"]["revision"]  # type: ignore[index]
        self.world.add(artifact(b"replaced", "card.md", revision, artifact_class="model"))
        self.rejects("source_conflict", self.payload)


class Formats(Model):
    def test_unsafe_names(self) -> None:
        for name in ("pytorch_model.bin", "model.pt", "model.PTH", "x.pkl", "x.ckpt", "x.h5", "x.npy",
                     "modeling.py", "model.pkl.safetensors", "lib.so.1", "x.keras",
                     "x.pyd", "x.pyw", "x.pyo", "x.hdf"):
            with self.subTest(name):
                self.refused("prohibited_format", check_name, name)
        for name in ("model-00001-of-00002.safetensors", "tokenizer.json", "model.gguf"):
            check_name(name)

    def test_format_must_suit_the_role(self) -> None:
        self.rejects("prohibited_format", self.edited("weights-1.safetensors", format="json"))
        self.rejects("prohibited_format", self.edited("tokenizer.json", format="source_archive"))

    def test_the_published_name_is_checked_too(self) -> None:
        source = self.world.add(artifact(b"disguised", "card.pkl", artifact_class="model"))
        stored = source["payload"]["artifact"]
        self.rejects("prohibited_format", self.edited(
            "card.md", identity=source["envelope"]["subject"]["id"],
            artifact_digest=stored["digest"], size=stored["size"],
        ))

    def test_headers(self) -> None:
        def file(header: Any, data: int, length: int | None = None) -> tuple[str, bytes, int]:
            body = header if isinstance(header, bytes) else json.dumps(header).encode()
            size = len(body) if length is None else length
            return "safetensors", size.to_bytes(8, "little") + body, 8 + len(body) + data

        def tensor(start: int, end: int, shape: list[Any], dtype: str = "F32") -> dict[str, Any]:
            return {"dtype": dtype, "shape": shape, "data_offsets": [start, end]}

        check_header(*file({"a": tensor(0, 8, [2]), "b": tensor(8, 12, []), "__metadata__": {}}, 12))
        gguf = b"GGUF\x03\0\0\0" + (1).to_bytes(8, "little") + bytes(8)
        check_header("gguf", gguf, 100)
        self.refused("header_incomplete", check_header, "gguf", gguf[:8], 100)
        self.refused("malformed_header", check_header, "gguf", gguf[:8], 8)
        self.refused("malformed_header", check_header, "gguf", gguf[:8] + bytes(16), 100)
        for name, arguments in {
            "pickle": ("safetensors", b"\x80\x04\x95" + b"\0" * 20, 23),
            "zip": ("safetensors", b"PK\x03\x04" + b"\0" * 20, 24),
            "gguf-magic": ("gguf", b"PK\x03\x04\0\0\0\0", 100),
            "unknown": ("pickle", b"", 0),
            "huge-header": file({}, 0, length=1 << 40),
            "short": ("safetensors", b"\0", 1),
        }.items():
            with self.subTest(name):
                self.refused("prohibited_format", check_header, *arguments)
        for name, header, data in (
            ("overlap", {"a": tensor(0, 8, [2]), "b": tensor(4, 12, [2])}, 12),
            ("gap", {"a": tensor(4, 12, [2])}, 12),
            ("trailing", {"a": tensor(0, 8, [2])}, 9),
            ("shape", {"a": tensor(0, 8, [3])}, 8),
            ("negative", {"a": tensor(0, 4, [-1, -1])}, 4),
            ("boolean", {"a": tensor(0, 4, [True])}, 4),
            ("dtype", {"a": tensor(0, 4, [1], "OBJECT")}, 4),
            ("empty", {}, 0),
            ("shape-object", {"a": {**tensor(0, 4, []), "shape": {}}}, 4),
            ("shape-text", {"a": {**tensor(0, 4, []), "shape": ""}}, 4),
            ("metadata", {"a": tensor(0, 4, [1]), "__metadata__": {"x": [1]}}, 4),
            ("metadata-list", {"a": tensor(0, 4, [1]), "__metadata__": []}, 4),
        ):
            with self.subTest(name):
                self.refused("malformed_header", check_header, *file(header, data))
        self.refused("duplicate_key", check_header, *file(b'{"a":{},"a":{}}', 0))
        format, head, size = file({"a": tensor(0, 8, [2])}, 8)
        self.refused("header_incomplete", check_header, format, head[:-1], size)


class Data(Model):
    def with_data(self, *uses: dict[str, Any], **changes: Any) -> dict[str, Any]:
        return {**self.payload, "datasets": list(uses), **changes}

    def test_overlap_by_record(self) -> None:
        train = self.world.dataset("a", main=("one", "shared"))
        test = self.world.dataset("b", main=("shared", "two"))
        for purpose in ("pretraining", "fine_tuning", "validation", "calibration"):
            with self.subTest(purpose):
                self.rejects("train_evaluation_overlap", self.with_data(
                    use(train, purpose, "main"), use(test, "evaluation", "main")
                ))
        self.rejects("train_evaluation_overlap", self.with_data(
            use(test, "pretraining", "main"), use(test, "evaluation", "main")
        ))

    def test_overlap_through_the_base_model(self) -> None:
        seen = self.world.dataset("seen", main=("shared",))
        fresh = self.world.dataset("fresh", main=("shared",))
        base = self.world.manifest(self.with_data(use(seen, "pretraining", "main")), "base")
        payload = self.with_data(use(fresh, "evaluation", "main"), base_model=ref(base))
        self.rejects("train_evaluation_overlap", payload)
        del self.world.records[base["envelope"]["digest"]]
        self.rejects("base_manifest_missing", payload)

    def test_splits_name_known_unconflicted_bytes(self) -> None:
        data = self.world.dataset("a", main=("one",))
        split = data["payload"]["splits"][0]
        for code, change in (
            ("split_mismatch", {"artifact_digest": digest("0")}),
            ("unknown_identity", {"identity": "source:acquired_artifact:" + "0" * 64}),
        ):
            wrong = self.world.keep(
                "model.dataset", "synthetic:wrong", {**data["payload"], "splits": [{**split, **change}]}
            )
            self.rejects(code, self.with_data(use(wrong, "pretraining", "main")))
        self.world.add(artifact(b"replaced", "a-main", artifact_class="dataset"))
        self.rejects("source_conflict", self.with_data(use(data, "pretraining", "main")))

    def test_missing_or_malformed_indexes(self) -> None:
        data = self.world.dataset("a", main=("one", "two"))
        payload = self.with_data(use(data, "pretraining", "main"))
        self.rejects("unknown_split", self.with_data(use(data, "pretraining", "other")))
        split = data["payload"]["splits"][0]
        content = self.world.documents.pop(split["index_digest"])
        self.rejects("split_index_missing", payload)
        self.world.documents[split["index_digest"]] = content + b"\n"
        self.rejects("split_index_missing", payload)
        lines = hashes("one", "two").splitlines(keepends=True)
        for number, bad in enumerate((lines[1] + lines[0], lines[0] * 2, lines[0], b"not a hash\n")):
            source = self.world.add(artifact(bad, f"bad-{number}", artifact_class="dataset"))
            bad_digest = source["payload"]["artifact"]["digest"]
            self.world.documents[bad_digest] = bad
            broken = self.world.keep("model.dataset", f"synthetic:bad:{number}", {
                **data["payload"], "splits": [{**split, "index_digest": bad_digest}],
            })
            with self.subTest(number):
                self.rejects("malformed_index", self.with_data(use(broken, "pretraining", "main")))
        self.world.records.clear()
        self.rejects("dataset_missing", payload)


class Builders(Model):
    def test_unverified_builder(self) -> None:
        manifest = self.world.manifest(self.payload)
        accept = self.world.verifier.manifest
        self.refused("builder_not_verified", accept, manifest, None, T1)
        self.refused("builder_not_verified", accept, manifest, self.world.attest(manifest, by="impostor"), T1)
        forged = copy(self.world.attest(manifest))
        forged["auth"]["mac"] = "0" * 64
        self.refused("unauthenticated", accept, manifest, forged, T1)
        other = self.world.attest(manifest, build_digest=digest("0"))
        self.refused("attestation_mismatch", accept, manifest, other, T1)
        for outcome in ("FAIL", "DENY", "NO_DECISION"):
            said = self.world.attest(manifest, outcome=outcome)
            self.refused("attestation_negative", accept, manifest, said, T1)
        self.refused("future_policy_epoch", accept, manifest, self.world.attest(manifest, ahead=1), T1)
        self.world.store.revoke("builder:one")
        self.refused("revoked", accept, manifest, self.world.attest(manifest), T1)


class Qualification(Model):
    def setUp(self) -> None:
        super().setUp()
        self.record = self.world.manifest(self.payload)
        self.evaluation = self.world.dataset("held-out", main=("six", "seven"))
        self.approval = self.world.qualify(self.record, self.evaluation)

    def accept(self, record: Any = None, approval: Any = None, now: str = T1) -> None:
        record = record or self.record
        self.world.verifier.qualified(record, self.world.attest(record), approval or self.approval, now)

    def test_applies_to_the_exact_build(self) -> None:
        self.accept()

    def test_does_not_transfer_to_any_changed_part(self) -> None:
        for name, part in {
            "weights-1.safetensors": "weights", "tokenizer.json": "tokenizer", "config.json": "config",
            "runtime.img": "runtime", "quantizer.tar": "quantization", "adapter.safetensors": "adapters",
        }.items():
            with self.subTest(name):
                changed = self.world.bind(self.world.swap(self.payload, name, b"changed " + name.encode()))
                self.assertIn(part, differences(self.payload, changed))
                self.refused(
                    "qualification_not_transferable", self.accept, self.world.manifest(changed, "changed")
                )
        settings = copy(self.payload)
        settings["quantization"]["bits"] = 4
        self.assertEqual(differences(self.payload, settings), ["quantization"])
        self.refused("qualification_not_transferable", self.accept, self.world.manifest(settings, "bits"))

    def test_survives_a_documentation_change(self) -> None:
        changed = self.world.swap(self.payload, "card.md", b"clearer words")
        self.assertEqual(build_digest(changed), build_digest(self.payload))
        self.accept(self.world.manifest(changed, "documented"))

    def test_adapter_order_matters(self) -> None:
        two = copy(self.payload)
        two["adapters"].append({**two["adapters"][0], "name": "second"})
        reordered = {**two, "adapters": two["adapters"][::-1]}
        self.assertEqual(differences(two, reordered), ["adapters"])

    def test_reviewer_outcome_and_time(self) -> None:
        def refused(code: str, now: str = T1, **changes: Any) -> None:
            self.refused(code, self.accept, None, self.world.qualify(self.record, self.evaluation, **changes), now)

        refused("reviewer_not_independent", by="same_author")
        refused("reviewer_outside_governance", by="worker_reviewer")
        refused("qualification_not_passed", outcome="NO_DECISION")
        refused("qualification_expired", expires_at=T1)
        self.world.store.advance_epoch(self.world.ledger, "synthetic")
        self.refused("stale_policy_epoch", self.accept, None, self.approval)

    def test_evaluation_seen_in_training(self) -> None:
        contaminated = self.world.dataset("contaminated", main=("one", "eight"))
        approval = self.world.qualify(self.record, contaminated)
        self.refused("train_evaluation_overlap", self.accept, None, approval)

    def test_an_empty_evaluation_proves_nothing(self) -> None:
        empty = self.world.dataset("empty", main=())
        both = [{"dataset": ref(item), "splits": ["main"]} for item in (self.evaluation, empty)]
        for approval in (
            self.world.qualify(self.record, empty),
            self.world.qualify(self.record, empty, evaluations=both),
        ):
            self.refused("evaluation_empty", self.accept, None, approval)

    def test_undisclosed_training_data(self) -> None:
        for disclosure in ("partial", "unknown"):
            record = self.world.manifest({**self.payload, "training_data_disclosure": disclosure}, disclosure)
            self.world.verifier.manifest(record, self.world.attest(record), T1)
            self.refused(
                "training_data_unknown", self.accept, record, self.world.qualify(record, self.evaluation)
            )
        # A disclosed fine-tune of an undisclosed base is still undisclosed.
        child = self.world.manifest({**self.payload, "base_model": ref(record)}, "child")
        self.refused("training_data_unknown", self.accept, child, self.world.qualify(child, self.evaluation))


class Permissions(Model):
    def test_base_model_data_needs_rights_too(self) -> None:
        seen = self.world.dataset("seen", main=("eight",))
        base = self.world.manifest({**self.payload, "datasets": [use(seen, "pretraining", "main")]}, "base")
        child = self.world.manifest({**self.payload, "base_model": ref(base)}, "child")
        wanted = (seen["payload"]["splits"][0]["identity"], "training")
        self.assertIn(wanted, self.world.verifier.required_rights(child))

    def test_every_part_needs_its_own_live_right(self) -> None:
        world, reader = self.world, "worker:reader"
        record = world.manifest(self.payload)
        needed = world.verifier.required_rights(record)
        self.assertEqual({operation for _, operation in needed}, {"storage", "training", "fine_tuning"})
        decisions = {}
        for number, (identity, operation) in enumerate(sorted(needed)):
            source = world.store.records.head("source.identity", identity)
            assert source
            world.grant(source, f"g{number}", operations=[operation])
            decisions[identity, operation] = world.engine.decide(world.ask(source, operation=operation), T1)
        world.verifier.rights(record, decisions, reader, T1)
        key = next(item for item in sorted(needed) if item[1] == "training")
        missing = {k: v for k, v in decisions.items() if k != key}
        self.refused("rights_missing", world.verifier.rights, record, missing, reader, T1)
        storage = next(v for (_, operation), v in decisions.items() if operation == "storage")
        self.refused(
            "operation_mismatch", world.verifier.rights, record, {**decisions, key: storage}, reader, T1
        )
