"""The model portfolio is a consistent list of proposals, and nothing in it is approved (#39)."""

from fzkml_common import loads
from gen.model import build
from model_manifest import gaps
from routing import ROLES
from routing.portfolio import CAPABILITIES, ROOT, assess, candidates, proposal, weights_bytes
from support import ContractTest, copy


class PortfolioTest(ContractTest):
    def setUp(self) -> None:
        self.plan, self.records = proposal(), candidates()

    def test_every_capability_has_a_disposition_and_none_is_ready(self) -> None:
        rows = {row["capability"]: row for row in assess(self.plan, self.records)}
        self.assertEqual((len(rows), tuple(rows)), (11, CAPABILITIES))
        self.assertEqual(rows["formal_methods"]["missing"], ["no_benchmark_category"])
        for name, row in rows.items():
            self.assertTrue(row["missing"] or row["blocked"], name)
            for found in row["blocked"].values():
                self.assertLessEqual({"acquisition_not_approved", "rights_not_decided", "license_not_reviewed"}, set(found))

    def test_every_recorded_candidate_is_used_and_exact(self) -> None:
        self.assertEqual({*self.plan["models"], *self.plan["runtimes"]}, set(self.records))
        for name, record in self.records.items():
            body = record["payload"]
            self.assertEqual((body["status"], record["envelope"]["decision"]["outcome"]), ("CANDIDATE", "NO_DECISION"))
            self.assertEqual(name, body["source"]["repository"].split("/")[-1].lower())
            self.assertTrue(gaps(record))

    def test_a_contradictory_portfolio_is_refused(self) -> None:
        def changed(code: str, path: list[object], value: object) -> None:
            plan = copy(self.plan)
            place = plan
            for step in path[:-1]:
                place = place[step]
            place[path[-1]] = value
            self.refused(code, assess, plan, self.records)

        changed("not_a_proposal", ["default_route"], "qwen3-coder-next")
        changed("not_a_proposal", ["status"], "APPROVED")
        changed("capabilities_not_covered", ["capabilities"], self.plan["capabilities"][:-1])
        changed("unknown_candidate", ["models", "invented-model"], {"roles": ["coding"], "why": "x"})
        changed("unknown_candidate", ["runtimes", "invented-engine"], "x")
        changed("unknown_candidate", ["capabilities", 0, "models"], ["vllm"])
        changed("candidate_does_not_fit", ["capabilities", 0, "models"], ["qwen3-embedding-0.6b"])
        changed("unknown_scope", ["capabilities", 0, "roles"], ["wizard"])
        changed("unknown_scope", ["capabilities", 0, "roles"], [])
        changed("unknown_scope", ["capabilities", 0, "category"], "vibes")

    def test_what_the_portfolio_lacks_is_named(self) -> None:
        plan = copy(self.plan)
        plan["capabilities"][8]["models"] = ["qwen3-embedding-0.6b"]
        self.assertEqual(assess(plan, self.records)[8]["missing"], ["no_candidate_reranking"])
        plan["capabilities"][5]["models"], plan["capabilities"][1]["baseline"] = [], None
        rows = assess(plan, self.records)
        self.assertEqual((rows[5]["missing"], rows[1]["missing"]), (["no_benchmark_category", "no_candidate_formal_proof"], ["no_baseline"]))

    def test_memory_estimates_and_the_table_agree(self) -> None:
        text = (ROOT / "README.md").read_text()
        for name in self.plan["models"]:
            record = self.records[name]
            sizes = [f"{weights_bytes(record, bits) / 1e9:.1f}" for bits in (16, 8, 4)]
            self.assertIn(f"| `{name}` | {record['payload']['parameters']:,} | {' | '.join(sizes)} |", text)
            self.assertIn(record["payload"]["source"]["revision"][:12], text)
        self.refused("size_unknown", weights_bytes, self.records["vllm"], 8)
        self.refused("size_unknown", weights_bytes, record, 0)
        small = copy(record)
        small["payload"]["parameters"] = 3
        self.assertEqual(weights_bytes(small, 4), 2)

    def test_the_readme_lists_every_capability_and_role(self) -> None:
        text = (ROOT / "README.md").read_text()
        for name in CAPABILITIES:
            self.assertIn(f"`{name}`", text)
        self.assertEqual({role for item in self.plan["capabilities"] for role in item["roles"]} | {"hosted_escalation"}, set(ROLES))

    def test_only_a_candidate_record_counts(self) -> None:
        other = next(loads(data) for name, data in build().items() if name.startswith("valid/manifest"))
        self.refused("wrong_record_kind", assess, self.plan, {**self.records, "qwen3-coder-next": other})
