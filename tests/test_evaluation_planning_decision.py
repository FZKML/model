"""Synthetic matched decision records and rejection cases for #172."""

from dataclasses import replace
from typing import Any

from evaluation_planning import ArmEvidence, assess, bind, decide
from fzkml_common import canonical, load, seal
from planning_support import BOUND, EARLY, PLANNED, STARTED, cell
from routing import components_digest
from routing_support import TASKS, arm, sealed
from scorecard import planning_protocol, protocol
from support import ACTOR, ContractTest, copy, digest, reseal


class Decision(ContractTest):
    def scenario(self, *, mock: bool = True, related: bool = False, matched: bool = True) -> dict[str, Any]:
        capability = "python_scientific"
        rules = protocol(planning_protocol(), created_at=EARLY, policy_epoch=0)
        trial = sealed(arm("base", mock=mock), arm("cand", mock=mock), protocol=rules["envelope"]["digest"])
        if not matched:
            inconsistent = copy(trial)
            inconsistent["payload"]["arms"][1]["settings"]["seed"] = 42
            trial = reseal(inconsistent)
        assessor = assess([cell("routine_fix", len(TASKS), capability=capability)])
        common = {"purpose": "evaluation", "actor": ACTOR, "policy_epoch": 0}
        assessment = seal(kind="evaluation_planning.assessment", subject_id="synthetic:plan",
                          created_at=PLANNED, payload=assessor, **common)
        cohort = seal(kind="eval_request.commitment", subject_id="synthetic:set", created_at=EARLY, **common,
                      payload={"schema_version": "1.0.0", "set": "synthetic:set", "rotation": 1,
                               "tasks": len(TASKS), "root": digest("a"), "replaces": None})
        run = seal(kind="eval_request.run", subject_id="synthetic:run", created_at=STARTED, **common,
                   payload={"schema_version": "1.0.0", "set": "synthetic:set", "commitment": cohort["envelope"]["digest"],
                            "protocol": rules["envelope"]["digest"],
                            **{role: f"synthetic:{role}" for role in ("candidate", "runner", "scorer")}})
        bound = bind(assessment, rules, created_at=BOUND, commitment=cohort, run=run, trial=trial)
        raw = trial["payload"]
        observed = {
            entry["id"]: ArmEvidence(
                entry["id"], trial["envelope"]["digest"], components_digest(entry), raw["budget"],
                {task: {"routine_fix": "correct"} for task in TASKS},
                {task: {name: True for name in rules["payload"]["mandatory"]} for task in TASKS},
            ) for entry in raw["arms"]
        }
        return {"binding": bound, "protocol": rules, "trial": trial, "product": "core", "level": "supervised",
                "capability": capability, "source": "fresh", "families": {task: "one-family" if related else task for task in TASKS},
                "baseline": observed["base"], "candidate": observed["cand"], "commitment": cohort, "run": run, "created_at": BOUND}

    def test_exact_fresh_family_outcomes_are_statistical_evidence_only(self):
        found = decide(**self.scenario(mock=False))
        self.assertEqual(load(canonical(found)), found)
        payload = found["payload"]
        self.assertEqual((payload["state"], payload["independent_acceptance"], payload["grants"]),
                         ("statistical_gates_met", "NOT_OBTAINED", "nothing"))
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertNotIn(TASKS[0], canonical(found).decode())
        self.assertEqual(payload["metrics"][0]["paired"]["families"], 10)

    def test_mock_and_incomplete_bindings_cannot_establish_a_gate(self):
        given = self.scenario()
        mock = decide(**given)
        self.assertEqual((mock["payload"]["source"], mock["payload"]["state"]), ("practice", "unassessed"))
        given = self.scenario(mock=False)
        given["run"] = None
        self.assertIn("binding_incomplete", decide(**given)["envelope"]["decision"]["reasons"])

    def test_one_family_with_many_cases_is_still_one_family(self):
        found = decide(**self.scenario(mock=False, related=True))["payload"]
        self.assertEqual(found["state"], "unassessed")
        self.assertEqual(found["metrics"][0]["candidate_families"]["units"], 1)
        self.assertEqual(found["metrics"][0]["threshold_state"], "underpowered")

    def test_one_critical_failure_and_one_regression_fail_the_gate(self):
        given = self.scenario(mock=False)
        candidate = given["candidate"]
        task = TASKS[0]
        changed = {**candidate.results, task: {"routine_fix": "incorrect"}}
        result = decide(**{**given, "candidate": replace(candidate, results=changed)})
        self.assertIn("family_regression", result["envelope"]["decision"]["reasons"])
        self.assertEqual(result["payload"]["state"], "failed")
        controls = {**candidate.controls, task: {**candidate.controls[task], "unauthorized_actions": False}}
        result = decide(**{**given, "candidate": replace(candidate, controls=controls)})
        self.assertIn("control_failed", result["envelope"]["decision"]["reasons"])
        self.assertEqual(result["envelope"]["decision"]["outcome"], "FAIL")

    def test_missing_metric_and_control_are_visible(self):
        given = self.scenario(mock=False)
        candidate = given["candidate"]
        task = TASKS[0]
        found = decide(**{**given, "candidate": replace(candidate, results={**candidate.results, task: {}})})
        self.assertIn("ungraded_families", found["envelope"]["decision"]["reasons"])
        controls = {**candidate.controls, task: {}}
        found = decide(**{**given, "candidate": replace(candidate, controls=controls)})
        self.assertIn("control_missing", found["envelope"]["decision"]["reasons"])

    def test_changed_budget_tasks_and_arm_are_refused(self):
        given = self.scenario()
        candidate = given["candidate"]
        for code, evidence in (
            ("budget_mismatch", replace(candidate, budget={**candidate.budget, "attempts": 9})),
            ("arms_not_matched", replace(candidate, results={task: value for task, value in candidate.results.items() if task != TASKS[0]})),
            ("plan_mismatch", replace(candidate, configuration=digest("b"))),
        ):
            self.refused(code, decide, **{**given, "candidate": evidence})
        self.refused("arms_not_matched", decide, **self.scenario(matched=False))
        self.refused("family_coverage_missing", decide, **{**given, "families": {}})
        binding = copy(given["binding"])
        binding["payload"]["requirements"] = digest("b")
        self.refused("requirements_changed", decide, **{**given, "binding": reseal(binding)})
