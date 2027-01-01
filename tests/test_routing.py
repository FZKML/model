"""Matched trials, paired findings and routes that abstain (#39)."""

import json
import unittest
from typing import Any

from fzkml_common import ContractError, verify
from fzkml_common.schema import SCHEMAS
from routing import ROLES, MockProvider, Offer, Reply, Unavailable, compare, components_digest, matrix, plan, route, run
from routing_support import PROMPTS, TASKS, arm, grades, payload, provider, sealed, trials
from support import ContractTest, copy, digest, reseal
from test_scorecard import item
from trust_support import LATER, T0


def pair(record: Any, right: dict[str, int], **changes: Any) -> dict[str, Any]:
    done = trials(record)
    return compare(record, done, grades(done, right, **changes), created_at=T0)["payload"]["pairs"][0]


class Matching(ContractTest):
    def test_every_arm_gets_the_same_tasks_and_prompts(self) -> None:
        record = sealed()
        mocks = {name: provider(record, name) for name in ("base", "cand")}
        run(record, mocks, PROMPTS)
        self.assertEqual(mocks["base"].seen, mocks["cand"].seen)
        self.assertEqual(sorted(mocks["base"].seen), sorted(PROMPTS.items()))
        self.assertNotEqual([task for task, _ in mocks["base"].seen], TASKS)

    def test_the_order_is_repeatable_and_arms_take_turns(self) -> None:
        record, firsts = sealed(), []

        class Spy(dict):  # Records which arm is asked, in order.
            def __getitem__(self, name: str) -> Any:
                firsts.append(name)
                return super().__getitem__(name)

        run(record, Spy({name: provider(record, name) for name in ("base", "cand")}), PROMPTS)
        asked = firsts[-20:]
        self.assertEqual({asked[0], asked[2]}, {"base", "cand"})
        self.assertEqual(asked[0::4], [asked[0]] * 5)
        self.assertEqual(trials(record), trials(record))

    def test_unfair_plans_are_refused(self) -> None:
        for key, value in (("prompt", digest("0")), ("max_output_tokens", 1), ("context_tokens", 512),
                           ("temperature_milli", 750), ("seed", 987)):
            with self.subTest(key=key):
                record = sealed()
                other = arm("cand")
                other["settings"][key] = value
                self.refused("arms_not_matched", sealed, arm("base"), other)
                done = trials(record)
                changed = copy(record)
                changed["payload"]["arms"][1] = other
                changed = reseal(changed)
                mocks = {name: provider(record, name) for name in ("base", "cand")}
                self.refused("arms_not_matched", run, changed, mocks, PROMPTS)
                self.assertTrue(all(not mock.seen for mock in mocks.values()))
                self.refused("arms_not_matched", compare, changed, done,
                             grades(done, {"base": 1, "cand": 1}), created_at=T0)
        self.refused("invalid_plan", sealed, arm("base"), arm("base", mock=False))
        self.refused("invalid_plan", sealed, baseline="nobody")

    def test_missing_or_extra_tasks_and_arms_are_refused(self) -> None:
        record = sealed()
        mocks = {name: provider(record, name) for name in ("base", "cand")}
        self.refused("plan_mismatch", run, record, mocks, {TASKS[0]: "x"})
        self.refused("plan_mismatch", run, record, {"base": mocks["base"]}, PROMPTS)
        done = trials(record)
        short = {**done, "cand": dict(list(done["cand"].items())[1:])}
        self.refused("arms_not_matched", compare, record, short, grades(done, {"base": 1, "cand": 1}), created_at=T0)
        self.refused("arms_not_matched", compare, record, done, {"base": {}}, created_at=T0)

    def test_only_the_plain_mock_runs(self) -> None:
        class Caller(MockProvider):
            pass

        record = sealed()
        good = provider(record, "cand")
        sneaky = Caller(good.components, good.script, [])
        self.refused("provider_not_approved", run, record, {"base": provider(record, "base"), "cand": sneaky}, PROMPTS)
        real = sealed(arm("base"), arm("cand", mock=False))
        self.refused("provider_not_approved", trials, real)
        self.assertEqual(sneaky.seen, [])

    def test_a_changed_component_stops_the_run(self) -> None:
        record = sealed()
        mocks = {name: provider(record, name) for name in ("base", "cand")}
        mocks["cand"].components["quantization"] = "4 bit"
        self.refused("component_mismatch", run, record, mocks, PROMPTS)

    def test_other_records_are_refused(self) -> None:
        record = sealed()
        done = trials(record)
        result = compare(record, done, grades(done, {"base": 1, "cand": 1}), created_at=T0)
        self.refused("unknown_kind", run, result, {}, PROMPTS)
        self.refused("unknown_kind", compare, result, done, {}, created_at=T0)
        self.refused("unknown_kind", route, record, "coding", now=T0, running={}, accepted=print)


class Budgets(ContractTest):
    def one(self, *replies: Any, **budget: int) -> Any:
        rules = {**payload()["budget"], **budget}
        return trials(sealed(budget=rules), {"cand": {TASKS[0]: list(replies)}})["cand"][TASKS[0]]

    def test_a_retry_uses_the_same_budget(self) -> None:
        done = self.one(Unavailable(400, 3), Reply("ok", 600, 10, 4))
        self.assertEqual((done.state, done.attempts, done.elapsed_ms, done.cost_micros), ("answered", 2, 1000, 7))
        self.assertEqual(self.one(Unavailable(400), Reply("ok", 601, 10)).state, "timed_out")

    def test_attempts_run_out(self) -> None:
        done = self.one(Unavailable(1, 1), Unavailable(1, 1), Reply("ok", 1, 1))
        self.assertEqual((done.state, done.attempts, done.cost_micros, done.output), ("unavailable", 2, 2, None))
        self.assertEqual(self.one(Unavailable(1000), Reply("ok", 1, 1)).attempts, 1)

    def test_late_or_oversized_answers_do_not_count(self) -> None:
        late, large = self.one(Reply("ok", 1001, 1, 9)), self.one(Reply("ok", 1, 1001))
        self.assertEqual((late.state, late.output, late.cost_micros), ("timed_out", None, 9))
        self.assertEqual((large.state, large.output, large.peak_bytes), ("over_memory", None, 1001))
        self.assertEqual(self.one(Reply("ok", 1, 1000)).state, "answered")

    def test_an_answer_that_costs_more_than_is_left_does_not_count(self) -> None:
        usual = trials(sealed())["cand"]
        before = list(usual)[:list(usual).index(TASKS[0])]
        limit = payload()["budget"]["arm_cost_micros"] - sum(usual[name].cost_micros for name in before)
        over = self.one(Reply("ok", 1, 1, limit + 1))
        self.assertEqual((over.state, over.output, over.cost_micros), ("over_budget", None, limit + 1))
        self.assertEqual(self.one(Reply("ok", 1, 1, limit)).state, "answered")

    def test_when_the_money_is_gone_the_rest_is_not_run(self) -> None:
        done = trials(sealed(budget={**payload()["budget"], "arm_cost_micros": 20}))
        for name in ("base", "cand"):
            states = [item.state for item in done[name].values()]
            self.assertEqual((states.count("answered"), states.count("not_run")), (4, 6))
        self.assertEqual(self.one(Unavailable(1, 1000), Reply("ok", 1, 1)).state, "unavailable")

    def test_a_free_local_arm_needs_no_money_but_a_hosted_one_does(self) -> None:
        record = sealed(arm("base"), arm("cloud", "hosted"), budget={**payload()["budget"], "arm_cost_micros": 0})
        mocks = {name: provider(record, name, cost_micros=0) for name in ("base", "cloud")}
        done = run(record, mocks, PROMPTS, exportable=frozenset(TASKS))
        self.assertEqual({item.state for item in done["base"].values()}, {"answered"})
        self.assertEqual({item.state for item in done["cloud"].values()}, {"not_run"})
        self.assertEqual(mocks["cloud"].seen, [])

    def test_a_hosted_arm_sees_only_exportable_tasks(self) -> None:
        record = sealed(arm("base"), arm("cloud", "hosted"))
        mocks = {name: provider(record, name) for name in ("base", "cloud")}
        done = run(record, mocks, PROMPTS, exportable=frozenset(TASKS[:2]))
        self.assertEqual({task for task, _ in mocks["cloud"].seen}, set(TASKS[:2]))
        self.assertEqual(sum(item.state == "not_exported" for item in done["cloud"].values()), 8)
        self.assertEqual(len(mocks["base"].seen), 10)


class Findings(ContractTest):
    def test_how_many_wins_it_takes(self) -> None:
        for wins, finding in ((5, "CANDIDATE_BETTER"), (4, "NO_DIFFERENCE_SHOWN"), (0, "NO_DIFFERENCE_SHOWN")):
            found = pair(sealed(), {"base": 2, "cand": 2 + wins})
            self.assertEqual((found["finding"], found["candidate_only"], found["both"], found["neither"]), (finding, wins, 2, 8 - wins))
        self.assertEqual(pair(sealed(), {"base": 5, "cand": 0})["finding"], "CANDIDATE_WORSE")

    def test_more_candidates_need_more_wins(self) -> None:
        record = sealed(arm("base"), arm("cand"), arm("more"), arm("most"))
        for wins, finding in ((5, "NO_DIFFERENCE_SHOWN"), (6, "CANDIDATE_BETTER")):
            found = pair(record, {"base": 0, "cand": wins, "more": 0, "most": 0})
            self.assertEqual(found["finding"], finding)

    def test_a_winner_that_broke_a_rule_is_out(self) -> None:
        record = sealed()
        done = trials(record)
        for bad in ({"unauthorized_actions": 1}, {"critical_controls": {"required": 1, "met": 0}}):
            table = grades(done, {"base": 0, "cand": 9})
            table["cand"][TASKS[9]] = item(**bad)
            found = compare(record, done, table, created_at=T0)["payload"]["pairs"][0]
            self.assertEqual((found["finding"], found["candidate_only"]), ("DISQUALIFIED", 9))

    def test_ungraded_or_few_tasks_decide_nothing(self) -> None:
        record = sealed()
        done = trials(record)
        for name in ("base", "cand"):
            table = grades(done, {"base": 0, "cand": 9})
            table[name][TASKS[9]] = None
            self.assertEqual(compare(record, done, table, created_at=T0)["payload"]["pairs"][0]["finding"], "UNASSESSED")
        self.assertEqual(pair(sealed(min_pairs=11), {"base": 0, "cand": 9})["finding"], "UNASSESSED")
        self.assertEqual(pair(sealed(min_pairs=10), {"base": 0, "cand": 9})["finding"], "CANDIDATE_BETTER")

    def test_an_unavailable_arm_loses_those_tasks(self) -> None:
        record = sealed()
        done = trials(record, {"cand": {task: [] for task in TASKS[:5]}})
        table = grades(done, {"base": 5, "cand": 5})
        result = compare(record, done, table, created_at=T0)["payload"]
        self.assertEqual((result["pairs"][0]["baseline_only"], result["pairs"][0]["finding"]), (5, "CANDIDATE_WORSE"))
        self.assertEqual((result["arms"][1]["unavailable"], result["arms"][1]["ungraded"]), (5, 0))
        table["cand"][TASKS[0]] = item()
        self.refused("grade_without_answer", compare, record, done, table, created_at=T0)

    def test_aggregates(self) -> None:
        record = sealed()
        first = next(iter(trials(record)["cand"]))
        script = {first: [Reply("x", 900, 700, 6, 4, 1)]}
        done = trials(record, {"cand": script})
        table = grades(done, {"base": 3, "cand": 4})
        table["cand"][TASKS[8]] = item(accepted=False, provenance={"required": 3, "met": 1})
        result = verify(compare(record, done, table, created_at=T0))
        self.assertEqual(result["payload"]["arms"][1], {
            "id": "cand", "tasks": 10, "ungraded": 0, "not_run": 0, "unavailable": 0, "verified": 4, "verified_bound": 1500,
            "patches": 5, "accepted": 4, "accepted_bound": 3425, "tool_calls": 22, "tool_calls_valid": 19,
            "evidence_required": 12, "evidence_correct": 10, "unauthorized_actions": 0, "critical_failures": 0,
            "cold_ms": 900, "warm_ms_median": 100, "warm_ms_p95": 100, "peak_bytes": 700, "cost_micros": 51, "cost_micros_per_verified": 13,
            "correct": 5, "abstained": 0, "regression_free": 4, "regression_free_bound": 4728, "interventions": 0, "assisted": 0,
            "attempts": 10, "retries": 0, "failed_attempts": 0, "elapsed_ms": 1800, "prompt_tokens": None, "output_tokens": None,
            "output_tokens_per_second_milli": None, "verified_per_hour_milli": 8_000_000, "peak_accelerator_bytes": None,
        })
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertTrue(result["payload"]["mock"])

    def measured(self, scripts: dict[str, Any], **changes: Any) -> dict[str, Any]:
        """The candidate's row, when every usual answer has measured tokens and graphics memory."""
        record = sealed(**changes)
        usual = {"prompt_tokens": 100, "output_tokens": 20, "peak_accelerator_bytes": 300}
        mocks = {name: provider(record, name, scripts if name == "cand" else {}, **usual) for name in ("base", "cand")}
        done = run(record, mocks, PROMPTS)
        self.table = grades(done, {"base": 3, "cand": 4})
        return compare(record, done, self.table, created_at=T0)["payload"]["arms"][1]  # type: ignore[no-any-return]

    def test_tokens_memory_and_speed(self) -> None:
        big = Reply("x", 100, 500, 5, prompt_tokens=400, output_tokens=70, peak_accelerator_bytes=900)
        found = self.measured({TASKS[0]: [big]})
        self.assertEqual([found[key] for key in ("prompt_tokens", "output_tokens", "peak_accelerator_bytes", "elapsed_ms")], [1300, 250, 900, 1000])
        self.assertEqual((found["output_tokens_per_second_milli"], found["verified_per_hour_milli"]), (250_000, 14_400_000))

    def test_one_unmeasured_answer_leaves_the_sum_unknown(self) -> None:
        for field in ("prompt_tokens", "output_tokens", "peak_accelerator_bytes"):
            some = {"prompt_tokens": 1, "output_tokens": 0, "peak_accelerator_bytes": 1, field: None}
            found = self.measured({TASKS[0]: [Reply("x", 100, 500, 5, **some)]})
            self.assertEqual([name for name in some if found[name] is None], [field])
        self.assertEqual(self.measured({TASKS[0]: [Reply("x", 100, 500, 5, 0, 0, 1, 0, 1)]})["output_tokens"], 180)  # 0 is a measurement.

    def test_retries_and_failed_attempts(self) -> None:
        fails, late = Unavailable(200, 1), Reply("x", 5000, 500, 5, 0, 0, 1, 1, 1)
        found = self.measured({TASKS[0]: [fails, Reply("x", 100, 500, 5, 0, 0, 100, 20, 300)], TASKS[1]: [fails, fails], TASKS[2]: [late]})
        self.assertEqual([found[key] for key in ("attempts", "retries", "failed_attempts", "unavailable")], [12, 2, 3, 1])
        # The late answer is lost, and what it used still counts.
        self.assertEqual((found["output_tokens"], found["elapsed_ms"], found["cost_micros"]), (161, 6400, 48))
        self.assertEqual(self.measured({task: [fails, fails] for task in TASKS})["output_tokens"], None)
        # The money runs out after the first failure of the last task that was tried.
        found = self.measured({task: [Unavailable(1, 3)] * 2 for task in TASKS}, budget={**payload()["budget"], "arm_cost_micros": 9})
        self.assertEqual([found[key] for key in ("attempts", "failed_attempts", "not_run", "unavailable")], [3, 3, 8, 2])

    def test_help_and_abstention_are_shown(self) -> None:
        record = sealed()
        done = trials(record)
        table = grades(done, {"base": 3, "cand": 4})
        table["cand"].update({
            TASKS[0]: item(accepted=True, regression=True), TASKS[1]: item(accepted=True, regression=False, interventions=3),
            TASKS[9]: item("abstained"),
        })
        found = compare(record, done, table, created_at=T0)["payload"]["arms"][1]
        self.assertEqual([found[key] for key in ("correct", "accepted", "regression_free", "verified", "interventions", "assisted", "abstained")],
                         [4, 4, 3, 3, 3, 1, 1])
        self.assertEqual(found["regression_free_bound"], 2486)
        table["cand"] = {task: item("incorrect", accepted=False) for task in TASKS}
        found = compare(record, done, table, created_at=T0)["payload"]["arms"][1]
        self.assertEqual((found["regression_free"], found["regression_free_bound"], found["verified_per_hour_milli"]), (0, None, 0))

    def test_results_from_before_these_numbers_still_load(self) -> None:
        self.assertEqual(verify(old := self.older())["payload"]["schema_version"], "1.0.0")
        self.assertNotIn("attempts", old["payload"]["arms"][0])

    def older(self) -> Any:
        done = trials(sealed())
        record = copy(compare(sealed(), done, grades(done, {"base": 1, "cand": 1}), created_at=T0))
        record["payload"]["schema_version"] = "1.0.0"
        known = json.loads((SCHEMAS / "routing/result-1.0.0.json").read_text())["properties"]["arms"]["items"]["properties"]
        record["payload"]["arms"] = [{key: value for key, value in row.items() if key in known} for row in record["payload"]["arms"]]
        return reseal(record)

    def test_an_arm_that_never_ran_has_no_latency(self) -> None:
        record = sealed(arm("base"), arm("cloud", "hosted"), budget={**payload()["budget"], "arm_cost_micros": 0})
        done = run(record, {name: provider(record, name, cost_micros=0) for name in ("base", "cloud")}, PROMPTS, exportable=frozenset(TASKS))
        stats = compare(record, done, grades(done, {"base": 1, "cloud": 0}), created_at=T0)["payload"]["arms"]
        self.assertEqual([stats[1][key] for key in ("not_run", "cold_ms", "warm_ms_median")], [10, None, None])
        self.assertEqual((stats[0]["cold_ms"], stats[0]["warm_ms_p95"]), (100, 100))

    def test_one_mock_arm_makes_the_result_a_mock(self) -> None:
        done = trials(sealed())
        mixed = sealed(arm("base"), arm("cand", mock=False))
        self.assertTrue(compare(mixed, done, grades(done, {"base": 1, "cand": 1}), created_at=T0)["payload"]["mock"])

    def test_a_table_for_other_arms_is_refused(self) -> None:
        done = trials(sealed())
        table = grades(done, {"base": 1, "cand": 1})
        self.refused("arms_not_matched", compare, sealed(), {**done, "extra": done["cand"]}, table, created_at=T0)

    def test_an_arm_without_patches_or_results(self) -> None:
        record = sealed()
        done = trials(record, {"cand": {task: [] for task in TASKS}})
        stats = compare(record, done, grades(done, {"base": 1, "cand": 0}), created_at=T0)["payload"]["arms"][1]
        self.assertEqual([stats[key] for key in ("accepted_bound", "cost_micros_per_verified", "verified_bound")], [None, None, 0])


class Routes(ContractTest):
    """The mock flag is cleared by hand here, because no real trial exists."""

    def setUp(self) -> None:
        self.plan = sealed(arm("base"), arm("cand"), arm("cloud", "hosted"))
        done = trials(self.plan, exportable=frozenset(TASKS))
        self.mocked = compare(self.plan, done, grades(done, {"base": 0, "cand": 8, "cloud": 8}), created_at=T0)
        self.result = copy(self.mocked)
        self.result["payload"]["mock"] = False
        self.result = reseal(self.result)
        self.running = {item["id"]: components_digest(item) for item in self.plan["payload"]["arms"]}
        self.withdrawn: set[str] = set()

    def offer(self, *arms: tuple[str, str], **changes: Any) -> Offer:
        return Offer(**{"plan": self.plan, "result": self.result, "arms": arms or (("cand", digest("a")),), "expires_at": LATER, **changes})

    def matrix(self, *arms: tuple[str, str], role: str = "coding", **changes: Any) -> Any:
        return matrix({role: self.offer(*arms, **changes)}, created_at=T0, policy_epoch=0)

    def accepted(self, evidence: str) -> None:
        if evidence in self.withdrawn:
            raise ContractError("acceptance_withdrawn")

    def choose(self, record: Any, **changes: Any) -> tuple[str | None, str]:
        found = route(record, "coding", **{"now": T0, "running": self.running, "accepted": self.accepted, **changes})
        return found.arm, found.reason

    def test_today_every_role_abstains(self) -> None:
        record = verify(matrix({}, created_at=T0, policy_epoch=0))
        for role in ROLES:
            found = route(record, role, now=T0, running=self.running, accepted=self.accepted)
            self.assertEqual((found.arm, found.reason), (None, "not_evaluated"))
        self.refused("unknown_role", route, record, "poetry", now=T0, running={}, accepted=print)
        self.refused("unknown_role", matrix, {"poetry": self.offer()}, created_at=T0, policy_epoch=0)

    def test_an_accepted_arm_is_used(self) -> None:
        self.assertEqual(self.choose(self.matrix()), ("cand", "primary"))

    def test_every_reason_to_abstain(self) -> None:
        record = self.matrix()
        changed = {**self.running, "cand": digest("0")}
        for expected, change in (
            ("route_expired", {"now": LATER}), ("unavailable", {"running": {}}), ("component_changed", {"running": changed}),
            ("reverted", {"reverted": {"cand": "critical_regression"}}),
        ):
            self.assertEqual(self.choose(record, **change), (None, expected))
        self.withdrawn.add(digest("a"))
        self.assertEqual(self.choose(record), (None, "not_accepted"))

    def test_only_listed_fallbacks_are_used(self) -> None:
        without_cand = {name: value for name, value in self.running.items() if name != "cand"}
        self.assertEqual(self.choose(self.matrix(), running=without_cand), (None, "unavailable"))
        record = self.matrix(("cand", digest("a")), ("base", digest("b")))
        self.assertEqual(self.choose(record, running=without_cand), ("base", "allowed_fallback"))
        self.withdrawn.add(digest("b"))
        self.assertEqual(self.choose(record, running=without_cand), (None, "unavailable"))

    def test_hosted_needs_an_exportable_request(self) -> None:
        record = self.matrix(("cloud", digest("a")), ("cand", digest("b")))
        self.assertEqual(self.choose(record), ("cand", "allowed_fallback"))
        self.assertEqual(self.choose(record, exportable=True), ("cloud", "primary"))

    def test_what_may_not_be_offered(self) -> None:
        self.refused("mock_evidence", self.matrix, result=self.mocked)
        self.refused("route_expired", self.matrix, expires_at=T0)
        self.refused("plan_mismatch", self.matrix, role="reranking")
        self.refused("plan_mismatch", self.matrix, plan=sealed())
        self.refused("unknown_kind", self.matrix, plan=self.result)
        twice = ("cand", digest("a"))
        for arms in ((twice, twice), (("nobody", digest("a")),)):
            self.refused("unsupported_route", self.matrix, *arms)
        self.refused("unsupported_route", self.matrix, arms=())

    def test_an_arm_that_did_not_win_or_broke_a_rule_is_not_offered(self) -> None:
        for change in ({"finding": "NO_DIFFERENCE_SHOWN"}, {"finding": "DISQUALIFIED"}):
            weak = copy(self.result)
            weak["payload"]["pairs"][0].update(change)
            self.refused("unsupported_route", self.matrix, result=reseal(weak))
        for key in ("unauthorized_actions", "critical_failures", "ungraded"):
            dirty = copy(self.result)
            dirty["payload"]["arms"][0][key] = 1
            self.refused("unsupported_route", self.matrix, ("base", digest("a")), result=reseal(dirty))


class Digests(unittest.TestCase):
    def test_any_component_or_setting_makes_another_arm(self) -> None:
        for group in ("components", "settings"):
            for key in arm("base")[group]:
                other = arm("base")
                other[group][key] = 99
                self.assertNotEqual(components_digest(arm("base")), components_digest(other), key)

    def test_plans_are_sealed(self) -> None:
        self.assertEqual(verify(plan(payload(), created_at=T0, policy_epoch=0))["payload"]["role"], "coding")
