"""The selection matrix proposes and never selects, and its memory table comes from the publishers' files (#39)."""

import json
from typing import Any

from capacity_support import host
from fzkml_common import sha256
from observability import plan_capacity
from routing.choices import (
    AREAS,
    builds,
    check,
    choices,
    layouts,
    least_cache,
    model_layout,
    table,
    weights,
)
from routing.portfolio import ROOT, candidates, proposal
from support import ContractTest, copy, reseal
from trust_support import T1

AT = "2026-12-28T00:40:00Z"
PLAIN = {
    "model_type": "qwen3", "num_hidden_layers": 2, "num_key_value_heads": 3, "num_attention_heads": 6, "hidden_size": 24,
    "head_dim": 5, "use_sliding_window": False, "sliding_window": 7, "max_position_embeddings": 100, "torch_dtype": "bfloat16",
}


def candidate(config: dict[str, Any]) -> tuple[Any, bytes]:
    """A recorded candidate whose configuration file has these bytes."""
    data = json.dumps(config).encode()
    record = copy(candidates()["qwen3-4b"])
    listed = next(item for item in record["payload"]["files"] if item["path"] == "config.json")
    listed.update(sha256=sha256(data), git_blob=None, size=len(data))
    return reseal(record), data


class Matrix(ContractTest):
    def setUp(self) -> None:
        self.book, self.plan, self.needs, self.files = choices(), proposal(), layouts(), builds()

    def changed(self, code: str, path: list[Any], value: Any) -> None:
        book = copy(self.book)
        place = book
        for step in path[:-1]:
            place = place[step]
        place[path[-1]] = value
        self.refused(code, check, book, self.plan, self.needs, self.files)

    def test_it_covers_every_area_and_selects_nothing(self) -> None:
        check(self.book, self.plan, self.needs, self.files)
        self.assertEqual(tuple(item["id"] for item in self.book["areas"]), AREAS)
        self.assertIsNone(self.book["selected"])
        self.assertEqual({name for item in self.book["areas"] for name in item["larger_when"]} | set(self.book["always"]), set(self.book["conditions"]))
        used = {name for item in self.book["areas"] for name in (item["small"], *item["larger"])}
        self.assertEqual(set(self.plan["models"]) - used, {"deepseek-prover-v2-7b"})
        for item in self.plan["capabilities"]:
            if item["baseline"] in self.plan["models"]:
                self.assertIn(item["baseline"], {area["small"] for area in self.book["areas"] if item["id"] in area["capabilities"]})

    def test_a_contradictory_matrix_is_refused(self) -> None:
        self.changed("not_a_proposal", ["status"], "APPROVED")
        self.changed("not_a_proposal", ["selected"], "qwen3-4b")
        self.changed("areas_not_covered", ["areas"], self.book["areas"][1:])
        first = ["areas", 0]
        self.changed("unknown_candidate", [*first, "small"], "invented-model")
        self.changed("unknown_candidate", [*first, "larger"], ["invented-model"])
        self.changed("candidate_does_not_fit", [*first, "larger"], ["qwen3-embedding-4b"])
        self.changed("no_baseline", [*first, "without_model"], "")
        self.changed("no_baseline", [*first, "settled_by"], "")
        self.changed("no_baseline", [*first, "small"], None)
        self.changed("unknown_scope", [*first, "capabilities"], ["everything"])
        self.changed("unknown_scope", [*first, "capabilities"], [])
        self.changed("no_condition", [*first, "larger_when"], [])
        self.changed("no_condition", [*first, "larger_when"], ["it_is_newer"])
        self.changed("no_condition", [*first, "larger_when"], ["fits_measured_host"])
        self.changed("no_condition", ["always"], ["wins_matched_trial"])
        self.changed("not_larger", [*first, "larger"], ["qwen3-4b"])
        self.changed("unknown_candidate", ["builds"], {})
        self.changed("unknown_candidate", ["builds", "qwen3-4b-gguf", "of"], "invented-model")
        self.changed("size_mismatch", ["builds", "qwen3-4b-gguf", "files", "Q8_0", "bytes"], 1)
        self.refused("layout_missing", check, self.book, self.plan, {}, self.files)

    def test_the_documentation_shows_the_same(self) -> None:
        text = (ROOT / "README.md").read_text()
        for line in table(self.needs):
            self.assertIn(line, text)
        for item in self.book["areas"]:
            self.assertIn(f"| `{item['id']}` | {item['without_model']} | `{item['small']}` |", text)
        for item in self.book["runtimes"]:
            self.assertIn(f"{item['why']} | `{item['revision'][:7]}` |", text)
        for build in self.book["builds"].values():
            for name, file in build["files"].items():
                self.assertIn(f"| `{build['of']}` | {name} | {file['bytes'] / 1e9:.1f} |", text)


class Memory(ContractTest):
    def test_the_cache_is_counted_by_hand(self) -> None:
        record = model_layout("small", *candidate(PLAIN), created_at=AT)
        # Keys and values, 2 layers, 3 heads of 5 numbers, 2 bytes each: 120 bytes for each token.
        self.assertEqual((least_cache(record, 10, 1), least_cache(record, 10, 4)), (1200, 4800))
        self.assertEqual(least_cache(model_layout("small", *candidate({**PLAIN, "head_dim": None}), created_at=AT), 10, 1), 960)
        self.assertEqual(least_cache(model_layout("small", *candidate({**PLAIN, "use_sliding_window": True}), created_at=AT), 10, 1), 840)
        self.refused("context_exceeded", least_cache, record, 101, 1)
        self.refused("layout_unknown", least_cache, record, 10, 0)

    def test_an_unknown_architecture_stays_unknown(self) -> None:
        record = model_layout("other", *candidate({**PLAIN, "model_type": "invented"}), created_at=AT)
        self.assertIsNone(record["payload"]["cache"])
        self.refused("layout_unknown", least_cache, record, 10, 1)

    def test_only_the_listed_file_counts(self) -> None:
        record, data = candidate(PLAIN)
        self.refused("not_the_candidate", model_layout, "small", record, data.replace(b"24", b"25"), created_at=AT)

    def test_a_hybrid_keeps_its_fixed_state_open(self) -> None:
        cache = layouts()["qwen3-coder-next"]["payload"]["cache"]["groups"]
        self.assertEqual([(item["kind"], item["layers"]) for item in cache], [("attention", 12), ("state", 36)])
        self.assertIsNone(cache[1]["bytes_per_sequence"]["value"])

        made = model_layout("h", *candidate({**PLAIN, "model_type": "qwen3_next", "num_hidden_layers": 8, "full_attention_interval": 4}), created_at=AT)
        self.assertEqual([(item["kind"], item["layers"]) for item in made["payload"]["cache"]["groups"]], [("attention", 2), ("state", 6)])

    def test_no_recorded_model_can_be_planned_yet(self) -> None:
        found = plan_capacity(host(), list(layouts().values()), now=T1, policy_epoch=1)["payload"]
        self.assertEqual({row["status"] for row in found["builds"]}, {"UNASSESSED"})

    def test_each_layout_belongs_to_its_candidate(self) -> None:
        records = candidates()
        for name, layout in layouts().items():
            sizes = [item["size"] for item in records[name]["payload"]["files"] if item["role"] == "weights"]
            self.assertEqual((weights(layout), layout["payload"]["synthetic"]), (sum(sizes), False), name)
