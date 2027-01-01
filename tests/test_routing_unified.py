"""Mixed-domain plans, exact model pins and offline refusal cases."""

from dataclasses import replace

from fzkml_common import Ledger, canonical, load
from routing.unified import ToolObservation, generation_budget, trace
from support import ContractTest, copy, reseal
from unified_support import BUDGET, CAP, EXPIRES, Lab, cases, digest, replace_stage


class Unified(ContractTest):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lab = Lab()
        cls.addClassCleanup(cls.lab.close)

    def test_all_twenty_four_mixed_plans_compile_and_run_two_stages(self) -> None:
        seen = set()
        arms = ("deterministic", "future_specialization", "one_checkpoint")
        for name, stages in cases():
            with self.subTest(name=name):
                plan = self.lab.plan(name, stages)
                self.assertEqual(canonical(plan), canonical(self.lab.plan(name, stages[::-1])))
                seen.add(plan["envelope"]["digest"])
                observed = self.lab.tool_results(stages)
                self.assertEqual(self.lab.trace(plan, arms[0], observed)["payload"]["state"], "partial")
                self.assertEqual(self.lab.trace(plan, arms[1])["payload"]["state"], "unassessed")
                self.assertEqual(self.lab.trace(plan, arms[2], observed)["payload"]["state"], "partial")
                for stage in stages[2:]:
                    observed[stage.id] = self.lab.generate(plan, stage, observed)
                output = self.lab.trace(load(canonical(plan)), arms[2], observed)
                self.assertEqual(output["payload"]["state"], "complete")
                self.assertEqual(output["payload"]["independent_acceptance"], "NOT_OBTAINED")
                self.assertEqual(output, self.lab.trace(plan, arms[2], dict(reversed(list(observed.items())))))
                self.assertEqual(len([item for item in output["envelope"]["inputs"] if item["role"] == "receipt"]), 2)
        self.assertEqual(len(seen), 24)

    def test_invalid_plans(self) -> None:
        _, stages = next(cases())
        bad = {
            "cycle": (replace_stage(stages, "left", dependencies=("review",)), "cyclic_plan"),
            "missing dependency": (replace_stage(stages, "left", dependencies=("missing",)), "missing_dependency"),
            "duplicate stage": ((*stages, replace(stages[0], evidence=(digest("collision"),))), "duplicate_stage"),
            "missing domain": (replace_stage(stages, "left", domain=""), "unknown_scope"),
            "tool scope creep": (replace_stage(stages, "left", tool="policy_evidence"), "tool_not_permitted"),
            "missing evidence": (replace_stage(stages, "left", evidence=()), "schema_violation"),
            "wrong stage budget": (replace_stage(stages, "left", allowance=CAP), "tool_not_permitted"),
            "over output budget": (replace_stage(stages, "review", allowance=replace(CAP, output_tokens=25)), "budget_exceeded"),
            "over context": (replace_stage(stages, "review", allowance=replace(CAP, input_tokens=4096)), "context_exceeded"),
        }
        for name, (value, error) in bad.items():
            with self.subTest(name=name):
                self.refused(error, self.lab.plan, "invalid", value)
        self.refused("budget_exceeded", self.lab.plan, "invalid", stages, budget=replace(BUDGET, generations=1))

    def test_scope_and_stage_denials(self) -> None:
        _, stages = next(cases())
        plan = self.lab.plan("scope-denial", stages)
        tool = self.lab.tool_results(stages)
        for options, reason in (({"now": EXPIRES}, "scope_expired"), ({"policy_epoch": 1}, "stale_policy_epoch"),
                                ({"permit": lambda *_: False}, "scope_refused")):
            with self.subTest(reason=reason, options=list(options)):
                rows = self.lab.trace(plan, "one_checkpoint", tool, **options)["payload"]["stages"]
                self.assertEqual((rows[0]["reason"], rows[0]["result"], rows[0]["evidence"]), (reason, None, []))
        altered = copy(plan)
        altered["payload"]["scope"]["evidence"] = []
        self.refused("scope_mismatch", self.lab.trace, reseal(altered), "one_checkpoint")
        tool["left"] = ToolObservation(stages[0].tool, digest("unknown"), (digest("other"),))
        self.refused("evidence_incomplete", self.lab.trace, plan, "one_checkpoint", tool)
        self.refused("stage_not_ready", self.lab.trace, plan, "future_specialization", tool)
        self.refused("unknown_stage", self.lab.trace, plan, "one_checkpoint", {"unplanned": tool["left"]})

    def test_no_model_swap_and_no_early_generation(self) -> None:
        _, stages = next(cases())
        plan = self.lab.plan("proof-of-binding", stages)
        observed = self.lab.tool_results(stages)
        generation = self.lab.generate(plan, stages[2], observed)
        self.refused("stage_not_ready", self.lab.trace, plan, "one_checkpoint", {"combine": generation})
        self.refused("stage_not_ready", self.lab.trace, plan, "deterministic", {**observed, "combine": generation})
        for field in ("build", "tokenizer", "template", "manifest"):
            with self.subTest(field=field):
                drift = copy(plan)
                drift["payload"]["model"][field] = digest("swapped")
                self.refused("identity_mismatch", self.lab.trace, reseal(drift), "one_checkpoint")
        moved = copy(generation.request)
        moved["payload"]["nonce"] = "0" * 32
        self.refused("identity_mismatch", self.lab.trace, plan, "one_checkpoint",
                     {**observed, "combine": replace(generation, request=reseal(moved))})
        changed = copy(generation.receipt)
        changed["payload"]["build_digest"] = digest("untrusted")
        self.refused("receipt_missing", self.lab.trace, plan, "one_checkpoint",
                     {**observed, "combine": replace(generation, receipt=reseal(changed))})
        ledger = Ledger()
        self.addCleanup(ledger.close)
        ledger.append(reseal(changed))
        self.refused("identity_mismatch", trace, plan, self.lab.profile["record"], self.lab.manifest,
                     {**observed, "combine": replace(generation, receipt=reseal(changed))},
                     arm="one_checkpoint", now=self.lab.desk.now, policy_epoch=0, permit=self.lab.permit, receipts=ledger)
        request, _ = self.lab.request(plan, stages[3])
        self.refused("stage_not_ready", generation_budget, plan, self.lab.profile["record"], self.lab.manifest,
                     "review", request, observed, now=self.lab.desk.now, policy_epoch=0, permit=self.lab.permit)

    def test_denial_only_blocks_its_dependants(self) -> None:
        _, stages = next(cases())
        plan = self.lab.plan("partial-scope", stages)
        observed = self.lab.tool_results(stages)

        def permit(scope, stage, now):
            return stage["id"] != "right" and self.lab.permit(scope, stage, now)

        result = self.lab.trace(plan, "one_checkpoint", observed, permit=permit)["payload"]
        self.assertEqual(result["state"], "partial")
        rows = {row["id"]: row for row in result["stages"]}
        self.assertEqual(rows["left"]["state"], "completed")
        self.assertEqual(rows["right"]["reason"], "scope_refused")
        self.assertEqual(rows["combine"]["reason"], "dependency_abstained")
        self.assertIsNone(rows["right"]["result"])
