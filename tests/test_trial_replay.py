"""Matched trials replayed through real gateways with written replies (#146)."""

import contextlib
import io
import logging
import socket
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

from eval_isolation import DEVELOPMENT, Task
from fzkml_common import canonical, load
from gateway.adapters import HttpResponse
from gateway.offline import OfflineProvider
from observability import run_key
from observability.collect import ATTEMPT
from routing import Offer, compare, matrix
from scorecard.practice import Reply, grade, make
from support import ContractTest, copy, digest, reseal
from trial_replay import BASELINE, Arm, Review, Step, check_replay, check_report, cost_breakdown, drill_down, replay, routing_plan, solve
from trial_support import ABSTAIN, CAPS, SECRET, Provider, Trials, invented, mixed
from trust_support import LATER, T0, T1

MEAN, TESTS, PRIVACY = make("mandatory_calculation", 1), make("regression_detection", 2), make("privacy_security", 3)
TASKS = [MEAN, TESTS, PRIVACY]
HTML = b"<html>"


class ReplayCase(ContractTest):
    """One pair of gateways for all tests of a class. Building them is slow, and a replay leaves nothing behind in them."""

    trials: Trials

    @classmethod
    def setUpClass(cls) -> None:
        cls.trials = Trials()
        cls.addClassCleanup(cls.trials.close)
        cls.alpha, cls.beta = cls.trials.worlds["alpha"], cls.trials.worlds["beta"]

    def arm(self, done: Any, name: str) -> dict[str, Any]:
        found: dict[str, Any] = next(item for item in done.report["payload"]["arms"] if item["id"] == name)
        return found

    def rows(self, done: Any, name: str, task: Task) -> list[dict[str, Any]]:
        return drill_down(done.attempts, run_key(SECRET, f"{name}/{task.id}"))

    def one(self, *steps: Step, task: Task = MEAN, **options: Any) -> Any:
        """Only alpha gets a script, and only one task."""
        return self.trials.replay([task], {"alpha": {task.id: list(steps)}}, **options)

    def html(self, name: str) -> HttpResponse:
        return HttpResponse(200, f"http://{name}.invalid:8080", HTML)


class HandCalculated(ReplayCase):
    """Every number below was worked out by hand from the script, not copied from a report."""

    def test_the_totals(self) -> None:
        alpha, beta = self.alpha.step, self.beta.step
        scripts = {
            "alpha": {
                # A timeout, then the right answer. The first cost is unknown, the second is 100 + 2 x 10 = 120.
                MEAN.id: [alpha(answer=TimeoutError(), elapsed_ms=4000), alpha(solve(MEAN.prompt), given=100, made=10, elapsed_ms=1000)],
                TESTS.id: [alpha(given=50, made=5, elapsed_ms=500)],  # 50 + 2 x 5 = 60.
                # Cut off after 100 + 2 x 20 = 140, then unreadable with unknown time and cost.
                PRIVACY.id: [alpha("{", given=100, made=20, finish="length", elapsed_ms=2000), alpha(answer=self.html("alpha"), elapsed_ms=None, peak_bytes=None)],
            },
            "beta": {
                MEAN.id: [beta("no json", given=10, made=2, elapsed_ms=None, peak_bytes=900)],  # 4 x 10 + 8 x 2 = 56.
                PRIVACY.id: [beta(given=10, made=1, elapsed_ms=12_000)],  # 48, and later than the 10 seconds allowed.
            },
        }
        reviews = {"alpha": {MEAN.id: Review(60, 40), TESTS.id: Review(30, None)}, "beta": {PRIVACY.id: Review(9, 9)}}
        done = self.trials.replay(TASKS, scripts, reviews)
        check_report(done.report, done.attempts)
        found = self.arm(done, "alpha")
        most = 3840 + 2 * 256  # The highest cost of one attempt: 4096 tokens, of which at most 256 are made.
        self.assertEqual(found["tasks"], {"answered": 2, "timed_out": 0, "over_memory": 0, "over_budget": 0, "unavailable": 1, "not_run": 0})
        attempts = found["attempts"]
        self.assertEqual((attempts["total"], attempts["calls"], attempts["retries"]), (5, 5, 2))
        self.assertEqual({name: count for name, count in attempts["states"].items() if count}, {"COMPLETED": 2, "FAILED": 3})
        self.assertEqual(attempts["reasons"], [
            {"code": "malformed_reply", "count": 1}, {"code": "provider_failed", "count": 1},
            {"code": "reply_accepted", "count": 2}, {"code": "reply_truncated", "count": 1},
        ])
        self.assertEqual(found["attempt_ms"], {"count": 4, "median": 1000, "p95": 4000, "missing": 1})
        self.assertEqual(found["task_ms"], {"count": 2, "median": 500, "p95": 5000, "missing": 1})
        self.assertEqual((found["input_tokens"], found["output_tokens"]), ({"known": 250, "missing": 2}, {"known": 35, "missing": 2}))
        self.assertEqual(found["peak_bytes"], {"highest_known": 500, "missing": 1})
        self.assertEqual(found["cost_micros"], {"known": 320, "missing": 2, "charged": 320 + 2 * most})
        self.assertEqual(found["reviews"], {
            "count": 2, "unreviewed": 0, "seconds": {"known": 90, "missing": 0}, "cost_micros": {"known": 40, "missing": 1},
        })
        self.assertEqual(found["practice"], {"correct": 1, "incorrect": 0, "abstained": 1, "timed_out": 0, "invalid": 0, "no_answer": 1})

        found = self.arm(done, "beta")
        self.assertEqual(found["tasks"], {"answered": 1, "timed_out": 1, "over_memory": 0, "over_budget": 0, "unavailable": 1, "not_run": 0})
        self.assertEqual({name: count for name, count in found["attempts"]["states"].items() if count}, {"COMPLETED": 1, "REFUSED": 2, "TOO_LATE": 1})
        self.assertEqual((found["attempts"]["total"], found["attempts"]["calls"]), (4, 2))
        self.assertEqual(found["attempt_ms"], {"count": 1, "median": 12_000, "p95": 12_000, "missing": 1})
        self.assertEqual(found["cost_micros"], {"known": 104, "missing": 0, "charged": 104})
        self.assertEqual(found["peak_bytes"], {"highest_known": 900, "missing": 0})
        self.assertEqual(found["reviews"]["count"], 0)  # A late answer is no answer, so nobody reviewed it.
        self.assertEqual(found["reviews"]["unreviewed"], 1)
        self.assertEqual(found["practice"], {"correct": 0, "incorrect": 0, "abstained": 0, "timed_out": 1, "invalid": 1, "no_answer": 1})

        found = self.arm(done, BASELINE)
        self.assertEqual((found["attempts"]["total"], found["attempts"]["calls"], found["cost_micros"]["charged"]), (3, 0, 0))
        self.assertEqual(found["attempt_ms"], {"count": 0, "median": None, "p95": None, "missing": 3})
        self.assertEqual(found["practice"], {"correct": 2, "incorrect": 0, "abstained": 1, "timed_out": 0, "invalid": 0, "no_answer": 0})
        self.assertEqual([{key: value for key, value in pair.items() if type(value) is int} for pair in done.report["payload"]["pairs"]], [
            {"both": 2, "candidate_only": 0, "baseline_only": 1, "neither": 0}, {"both": 1, "candidate_only": 0, "baseline_only": 2, "neither": 0},
        ])


class SameBytes(ContractTest):
    def test_twice_and_in_another_order(self) -> None:
        def go(turn: int) -> list[bytes]:
            trials = Trials()
            self.addCleanup(trials.close)
            tasks = mixed(3)
            scripts, reviews = invented(trials, tasks)
            tasks, order = tasks[::turn], list(trials.worlds)[::turn]
            plan = trials.plan(tasks, routes=[trials.worlds[name].route() for name in order])
            arms = {name: trials.worlds[name].arm_for(dict(list(scripts[name].items())[::turn])) for name in order}
            done = replay(plan, arms, reviews=dict(list(reviews.items())[::turn]), secret=SECRET, now=T1)
            return [canonical(plan), canonical(done.report), *map(canonical, done.attempts)]

        self.assertEqual(go(1), go(-1))


class Attempts(ReplayCase):
    def test_a_timeout_then_an_answer(self) -> None:
        """The gateway's own limit is 60 seconds, so its clock ends the first call."""
        late, good = self.alpha.step(elapsed_ms=61_000), self.alpha.step(solve(MEAN.prompt))
        done = self.one(late, good, caps=replace(CAPS, task_ms=100_000))
        self.assertEqual([(row["state"], row["reason"]) for row in self.rows(done, "alpha", MEAN)], [("TIMED_OUT", "time_exceeded"), ("COMPLETED", "reply_accepted")])
        self.assertEqual((self.arm(done, "alpha")["tasks"]["answered"], self.arm(done, "alpha")["practice"]["correct"]), (1, 1))
        # The same script without time for a second attempt.
        done = self.one(late, good)
        self.assertEqual([row["state"] for row in self.rows(done, "alpha", MEAN)], ["TIMED_OUT"])

    def test_an_unknown_time_uses_up_the_task(self) -> None:
        done = self.one(self.alpha.step(answer=self.html("alpha"), elapsed_ms=None), self.alpha.step())
        (row,) = self.rows(done, "alpha", MEAN)
        self.assertEqual((row["elapsed_ms"], row["charged_ms"], row["cost_micros"]), (None, CAPS.task_ms, None))
        self.assertGreater(row["charged_micros"], 0)

    def test_too_much_memory(self) -> None:
        done = self.one(self.alpha.step(peak_bytes=1001))
        self.assertEqual([row["state"] for row in self.rows(done, "alpha", MEAN)], ["OVER_MEMORY"])
        self.assertEqual(self.arm(done, "alpha")["tasks"]["over_memory"], 1)

    def test_the_money_runs_out(self) -> None:
        """Room for one highest cost of 4352 and 120 more. The first answer costs 120, the second 122."""
        steps = {task.id: [self.alpha.step(made=10 + at)] for at, task in enumerate(TASKS)}
        caps = replace(CAPS, arm_cost_micros=4352 + 120)
        done = self.trials.replay(TASKS, {"alpha": {name: [self.alpha.step()] for name in steps}}, caps=caps)
        found = self.arm(done, "alpha")
        self.assertEqual((found["tasks"]["answered"], found["attempts"]["calls"], found["attempts"]["states"]["BUDGET_STOP"]), (2, 2, 2))
        self.assertEqual(found["cost_micros"], {"known": 240, "missing": 0, "charged": 240})
        self.assertLessEqual(found["cost_micros"]["charged"], caps.arm_cost_micros)
        # Arms do not share their money.
        self.assertEqual(self.arm(done, "beta")["attempts"]["states"]["BUDGET_STOP"], 6)  # 17408 never fits in.

    def test_an_unknown_cost_holds_the_money(self) -> None:
        steps = {task.id: [self.alpha.step(answer=TimeoutError(), elapsed_ms=1)] * 2 for task in TASKS}
        done = self.trials.replay(TASKS, {"alpha": steps}, caps=replace(CAPS, arm_cost_micros=2 * 4352))
        found = self.arm(done, "alpha")
        self.assertEqual((found["attempts"]["calls"], found["cost_micros"]), (2, {"known": 0, "missing": 2, "charged": 2 * 4352}))
        self.assertEqual((found["tasks"]["unavailable"], found["tasks"]["not_run"]), (1, 2))

    def test_nothing_is_measured_and_nothing_accepted(self) -> None:
        done = self.trials.replay(TASKS, {"alpha": {MEAN.id: [self.alpha.step()]}}, {"alpha": {MEAN.id: Review(1, 1)}})
        bases = {
            cell["basis"] for item in done.ledger.history(ATTEMPT)
            for cell in [*item["payload"]["usage"].values(), *item["payload"]["stages"].values(), item["payload"]["inference_calls"]]
        }
        self.assertEqual(bases, {"estimated", "missing"})
        body = done.report["payload"]
        self.assertEqual({arm["cost_per_accepted"]["withheld"] for arm in body["arms"]}, {"no_independent_decision"})
        self.assertEqual((body["synthetic"], body["eligible_for_promotion"], body["independent_acceptance"]), (True, False, "NOT_OBTAINED"))
        self.assertEqual(done.report["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(self.arm(done, "alpha")["cost_status"], "NO_ACCEPTED_RESULTS")

    def test_no_measurement_at_all(self) -> None:
        done = self.one(self.alpha.step(elapsed_ms=None, peak_bytes=None, accelerator_bytes=None))
        found = self.arm(done, "alpha")
        self.assertEqual(found["attempt_ms"], {"count": 0, "median": None, "p95": None, "missing": 1})
        self.assertEqual((found["peak_bytes"], found["accelerator_bytes"]), ({"highest_known": None, "missing": 1},) * 2)
        self.assertEqual(found["tasks"]["answered"], 1)
        # Routing gets the worst case, so that a gap never looks small.
        trial = done.trials["alpha"][MEAN.id]
        self.assertEqual((trial.peak_bytes, trial.elapsed_ms), (CAPS.peak_bytes, CAPS.task_ms))

    def test_routing_accepts_the_trials_but_never_routes_on_them(self) -> None:
        plan = self.trials.plan(TASKS)
        done = self.trials.replay(TASKS, {name: {task.id: [world.step()] for task in TASKS} for name, world in self.trials.worlds.items()}, plan=plan)
        trial_plan = routing_plan(plan)
        grades = {name: {task.id: grade(task, Reply(row[task.id].output)) for task in TASKS} for name, row in done.trials.items()}
        result = compare(trial_plan, done.trials, grades, created_at=T1)  # type: ignore[arg-type]
        for stated in result["payload"]["arms"]:
            self.assertEqual(stated["attempts"], self.arm(done, stated["id"])["attempts"]["total"])
        self.refused("mock_evidence", matrix, {"generalist": Offer(trial_plan, result, [(BASELINE, digest("a"))], LATER)}, created_at=T1, policy_epoch=0)


class Private(ReplayCase):
    def test_no_prompt_answer_or_canary_gets_out(self) -> None:
        secret = "canary-of-the-provider-4417093258"
        steps = {
            MEAN.id: [self.alpha.step(secret)], TESTS.id: [self.alpha.step(answer=RuntimeError(secret))],
            PRIVACY.id: [self.alpha.step(answer=HttpResponse(200, "http://alpha.invalid:8080", secret.encode()))],
        }
        out, log = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(log)
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            done = self.trials.replay(TASKS, {"alpha": steps}, {"alpha": {MEAN.id: Review(1, 1)}})
        kept = "".join(map(repr, map(tuple, done.ledger.db.execute("SELECT * FROM records").fetchall())))
        seen = "".join([out.getvalue(), log.getvalue(), kept, *(canonical(item).decode() for item in [done.report, *done.attempts])])
        self.assertIn("run:", seen)
        for task in TASKS:
            for text in (task.id, task.canary, task.answer, task.prompt[:60], DEVELOPMENT, secret, SECRET.decode()):
                self.assertNotIn(text, seen)

    def test_no_socket(self) -> None:
        with mock.patch.object(socket, "socket", side_effect=AssertionError), mock.patch.object(socket, "create_connection", side_effect=AssertionError):
            self.assertEqual(self.arm(self.one(self.alpha.step()), "alpha")["tasks"]["answered"], 1)

    def test_an_unknown_run(self) -> None:
        self.refused("unknown_attempt", drill_down, self.one().attempts, "run:" + "0" * 32)


class Plans(ReplayCase):
    def test_only_public_practice(self) -> None:
        blind = Task("synthetic:blind:1", "routine_fix", "A held-out question.", "secret", "canary")
        for name in ("practice:mandatory_calculation:01", "practice:other:1", "practice:privacy_security:1\n", "practice:privacy_security:", "1"):
            with self.subTest(name):
                self.refused("not_a_practice_task", self.trials.plan, [replace(blind, id=name)])
        self.refused("not_a_practice_task", self.trials.plan, [blind])
        for name in ("specialist:rust_features:1", "specialist:other:1:2", "specialist:rust_features:1:1000", "specialist:rust_features:01:2",
                     "specialist:rust_features:1:2:", "specialist:rust_features:1:2:be_kind", "specialist:rust_features:1:2\n"):
            with self.subTest(name):
                self.refused("not_a_practice_task", self.trials.plan, [replace(blind, id=name)])
        # A task that carries a known name brings nothing but the name.
        marked = replace(MEAN, prompt="A held-out question.", answer="secret")
        self.assertEqual(canonical(self.trials.plan([marked])), canonical(self.trials.plan([MEAN])))

    def test_only_an_address_that_cannot_exist(self) -> None:
        route = self.alpha.route()
        for address in ("http://127.0.0.1:8080", "http://localhost", "https://api.example.com/v1", "http://alpha.invalid.example.com", "http://alpha.invalid/v1", "http://a@alpha.invalid"):
            profile = copy(route.profile)
            profile["payload"]["destination"] = address
            self.refused("live_endpoint", self.trials.plan, TASKS, routes=[replace(route, profile=reseal(profile))])
        profile = copy(route.profile)
        profile["payload"].update(route="hosted", backend="hosted")
        self.refused("live_endpoint", self.trials.plan, TASKS, routes=[replace(route, profile=reseal(profile))])

    def test_a_backend_that_cannot_count(self) -> None:
        profile = copy(self.alpha.route().profile)
        for backend in ("mlx_lm", "mock"):
            profile["payload"]["backend"] = backend
            self.refused("token_count_unavailable", self.trials.plan, TASKS, routes=[replace(self.alpha.route(), profile=reseal(profile))])

    def test_the_manifest_is_the_one_in_the_profile(self) -> None:
        alpha, beta = self.alpha.route(), self.beta.route()
        self.refused("manifest_mismatch", self.trials.plan, TASKS, routes=[replace(alpha, manifest=beta.manifest)])
        for name in ("build_digest", "tokenizer_digest", "template_digest"):
            profile = copy(alpha.profile)
            profile["payload"][name] = None if name == "template_digest" else digest("9")
            self.refused("manifest_mismatch", self.trials.plan, TASKS, routes=[replace(alpha, profile=reseal(profile))])
        self.refused("wrong_record_kind", self.trials.plan, TASKS, routes=[replace(alpha, manifest=alpha.profile)])

    def test_equal_limits(self) -> None:
        for name in ("context_tokens", "max_output_tokens", "timeout_seconds"):
            profile = copy(self.beta.route().profile)
            profile["payload"][name] -= 1
            self.refused("limits_not_equal", self.trials.plan, TASKS, routes=[self.alpha.route(), replace(self.beta.route(), profile=reseal(profile))])

    def test_a_contradictory_plan(self) -> None:
        alpha = self.alpha.route()
        for options in ({"routes": []}, {"routes": [alpha, alpha]}, {"routes": [replace(alpha, id=BASELINE)]}):
            self.refused("invalid_plan", self.trials.plan, TASKS, **options)
        for tasks in ([], [MEAN, MEAN]):
            self.refused("invalid_plan", self.trials.plan, tasks)

    def test_routing_sees_one_workload(self) -> None:
        plan = self.trials.plan(TASKS)
        arms = routing_plan(plan)["payload"]["arms"]
        self.assertEqual([arm["id"] for arm in arms], [BASELINE, "alpha", "beta"])
        self.assertEqual(len({canonical(arm["settings"]) for arm in arms}), 1)
        self.assertEqual(len({canonical(arm["components"]) for arm in arms}), 3)
        self.refused("unknown_kind", routing_plan, routing_plan(plan))


class Matching(ReplayCase):
    """What runs must be what was planned."""

    def setUp(self) -> None:
        self.plan = self.trials.plan([MEAN])
        self.arms = {name: world.arm_for({}) for name, world in self.trials.worlds.items()}

    def stopped(self, code: str, arms: dict[str, Arm] | None = None, plan: Any = None, **options: Any) -> None:
        self.refused(code, replay, plan or self.plan, self.arms if arms is None else arms, **{"reviews": {}, "secret": SECRET, "now": T1, **options})

    def test_arms_and_tasks(self) -> None:
        self.stopped("arm_missing", {"alpha": self.arms["alpha"]})
        self.stopped("plan_mismatch", {**self.arms, "gamma": self.arms["alpha"]})
        self.stopped("plan_mismatch", reviews={"gamma": {}})
        self.stopped("plan_mismatch", reviews={"alpha": {TESTS.id: Review()}})
        self.stopped("plan_mismatch", {**self.arms, "alpha": self.alpha.arm_for({TESTS.id: []})})
        self.stopped("unknown_kind", plan=routing_plan(self.plan))
        self.stopped("weak_key", secret=b"short")

    def test_another_build(self) -> None:
        self.stopped("manifest_mismatch", {**self.arms, "alpha": replace(self.arms["alpha"], manifest=self.arms["beta"].manifest)})
        self.stopped("manifest_mismatch", {**self.arms, "alpha": replace(self.arms["alpha"], profile=self.arms["beta"].profile)})
        # The plan is right, and the gateway behind the arm is another one.
        self.stopped("manifest_mismatch", {**self.arms, "alpha": replace(self.arms["alpha"], ask=lambda _, prompt: self.beta.run(profile=self.beta.signed))})

    def test_other_rules(self) -> None:
        plan = copy(self.plan)
        plan["payload"]["baseline"]["code"] = digest("9")
        self.stopped("component_mismatch", plan=reseal(plan))
        plan = copy(self.plan)
        plan["payload"]["prompts"] = digest("9")
        self.stopped("plan_mismatch", plan=reseal(plan))

    def test_an_easier_workload(self) -> None:
        def ask(change: Any) -> Any:
            def asked(provider: OfflineProvider, prompt: str) -> Any:
                with mock.patch.multiple(self.alpha, **{"most": 256, **{key: value for key, value in change.items() if key != "prompt"}}):
                    return self.alpha.ask(provider, change.get("prompt", prompt))
            return asked

        step = {MEAN.id: [self.alpha.step()]}
        for change in ({"prompt": "What is 1 + 1?"}, {"most": 255}, {"sampling": {"temperature_milli": 1, "seed": 7}}, {"sampling": {"temperature_milli": 0, "seed": 8}}):
            with self.subTest(change):
                arm = replace(self.alpha.arm_for(step), ask=ask(change))
                self.stopped("workload_mismatch", {**self.arms, "alpha": arm})

    def test_one_receipt_counts_once(self) -> None:
        kept: list[Any] = []

        def again(provider: OfflineProvider, prompt: str) -> Any:
            if not kept:
                kept.append(self.alpha.ask(provider, prompt))
            return kept[0]

        arm = replace(self.alpha.arm_for({MEAN.id: [self.alpha.step(answer=self.html("alpha"), elapsed_ms=1)] * 2}), ask=again)
        self.stopped("receipt_not_fresh", {**self.arms, "alpha": arm})


class Checked(ReplayCase):
    def test_detailed_costs_reconcile_receipts_and_preserve_no_decision(self) -> None:
        scripts = {"alpha": {MEAN.id: [self.alpha.step(elapsed_ms=61_000), self.alpha.step()],
                             TESTS.id: [self.alpha.step(answer=TimeoutError(), elapsed_ms=55_000),
                                        self.alpha.step(elapsed_ms=55_000)]}}
        done = self.trials.replay([MEAN, TESTS], scripts, caps=replace(CAPS, task_ms=100_000))
        self.addCleanup(done.ledger.close)
        check_replay(done)
        arms = {arm["id"]: arm for arm in done.report["payload"]["arms"]}
        details = cost_breakdown(done, now=T1)
        alpha, beta = details["alpha"]["payload"], details["beta"]["payload"]
        self.assertEqual(alpha["schema_version"], "1.2.0")
        self.assertEqual([alpha["dispositions"][name]["attempts"] for name in ("expired", "successful", "late")], [1, 1, 1])
        self.assertEqual(beta["dispositions"]["refused"]["attempts"], 4)
        self.assertIsNone(alpha["cost"]["per_accepted_microunits"])
        self.assertNotIn(MEAN.id.encode(), canonical(alpha))

        changed = copy(done.report)
        changed["payload"]["arms"][1]["reviews"]["cost_micros"]["known"] += 1
        self.refused("cost_not_reconciled", check_replay, replace(done, report=reseal(changed)))
        changed = copy(done.report)
        changed["payload"]["arms"][1]["summary"] = arms["beta"]["summary"]
        self.refused("summary_mismatch", check_replay, replace(done, report=reseal(changed)))

    def test_a_report_follows_from_its_attempts(self) -> None:
        done = self.one(self.alpha.step(answer=TimeoutError(), elapsed_ms=5), self.alpha.step())
        check_report(load(canonical(done.report)), [load(canonical(item)) for item in done.attempts][::-1])
        self.refused("attempts_incomplete", check_report, done.report, done.attempts[1:])
        self.refused("attempts_incomplete", check_report, done.report, [*done.attempts, done.attempts[0]])
        cheaper = copy(done.attempts)
        cheaper[-1]["payload"]["elapsed_ms"] = 0
        self.refused("attempts_incomplete", check_report, done.report, [*cheaper[:-1], reseal(cheaper[-1])])
        for change in (lambda arm: arm["cost_micros"].update(known=1), lambda arm: arm["attempts"].update(retries=0), lambda arm: arm["attempt_ms"].update(p95=5)):
            report = copy(done.report)
            before = canonical(report)
            change(report["payload"]["arms"][1])
            self.assertNotEqual(canonical(report), before)
            self.refused("totals_mismatch", check_report, reseal(report), done.attempts)
        self.refused("unknown_kind", check_report, done.attempts[0], done.attempts)
        self.refused("unknown_kind", check_report, done.report, [done.report])

    def test_an_arm_cannot_disappear(self) -> None:
        done = self.trials.replay([MEAN], {name: {MEAN.id: [world.step()]} for name, world in self.trials.worlds.items()})
        report = copy(done.report)
        del report["payload"]["arms"][-1]
        self.refused("totals_mismatch", check_report, reseal(report), done.attempts)


class Rules(unittest.TestCase):
    def test_right_or_silent(self) -> None:
        """On the two kinds it knows it is always right. On all others it says nothing."""
        for task in mixed(80):
            known = task.category in ("mandatory_calculation", "regression_detection")
            self.assertEqual(grade(task, Reply(solve(task.prompt)))["result"], "correct" if known else "abstained")

    def test_an_unreadable_prompt(self) -> None:
        for prompt in ("", "DATA", "DATA {", "DATA []", "DATA {}\nDATA {}", "What is 1 + 1?"):
            self.assertEqual(solve(prompt), ABSTAIN)


if __name__ == "__main__":
    unittest.main()
