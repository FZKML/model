"""What a level rests on: the real system, the platform in use, every control and separate people (#43)."""

import re
from pathlib import Path
from typing import Any

from fzkml_common import canonical, loads, sha256
from model_manifest import build_digest
from model_support import ModelWorld
from readiness import CRITERIA, EVENT, Readiness, alarm, control_alarm, invented, verdict_scope
from readiness_support import COMMITS, DOMAIN, PLATFORM, RAW, ReadinessWorld, card, climbed, matrix, observation
from reviewer_support import HEAD, IDS
from support import ContractTest, copy, digest, reseal
from test_readiness import WithWorld
from test_readiness_requirements import EVERY, place
from trust_boundary import Principal
from trust_support import LATER, T0, T1

NOTE = {"hardware": digest("a"), "model": digest("b")}


class Basis(WithWorld):
    """A test on invented data shows that code works. It never shows that a level is reached."""

    def with_one(self, name: str, *files: bytes, **seen: Any) -> Any:
        level, item = next(entry for entry in EVERY if entry[1]["id"] == name)
        given = self.world.verdicts(level)
        return self.world.ask(level, given={**given, name: self.world.verdict(*place(item), files=list(files) or None, seen=seen)})

    def test_no_requirement_of_any_level_accepts_a_synthetic_basis(self) -> None:
        for level in range(6):
            world = climbed(level - 1) if level else ReadinessWorld()
            self.addCleanup(world.close)
            before = world.states()
            given = world.verdicts(level)
            for _, item in (entry for entry in EVERY if entry[0] == level):
                for basis in ("synthetic", "emulated"):
                    with self.subTest(requirement=item["id"], basis=basis):
                        other = world.verdict(*place(item), seen={"basis": basis})
                        self.refused("synthetic_evidence_only", world.readiness.claim, world.ask(level, given={**given, item["id"]: other}), T1)
                given[item["id"]] = world.verdict(*place(item))
            self.assertEqual(world.states(), before)
            world.readiness.claim(world.ask(level, given=given), T1)  # Only the basis was in the way.

    def test_calling_it_operational_does_not_help_an_invented_source(self) -> None:
        practice, marked = copy(card()), copy(matrix())
        practice["payload"]["run"] = "practice:run"
        marked["envelope"]["purpose"] = "synthetic_test"
        on_mock = (Path(__file__).parent / "fixtures/worker/valid/run-succeeded-on-mock.json").read_bytes()
        for source in (canonical(reseal(practice)), canonical(reseal(marked)), on_mock):
            self.refused("synthetic_evidence_only", self.readiness.claim, self.with_one("rights_decided", source), T1)

    def test_every_mock_record_of_the_other_modules_is_refused(self) -> None:
        folder = Path(__file__).parent / "fixtures"
        found = set()
        for path in sorted(folder.glob("*/valid/*.json")):
            text = path.read_bytes()
            if re.search(rb'"mock":true|"(?:backend|boundary|hardware)":"mock"', text.replace(b" ", b"")):
                record = loads(text)
                self.assertTrue(invented(record), path.name)
                found.add(record["envelope"]["kind"])
        self.assertLessEqual({"inference.receipt", "parser.run", "routing.plan", "routing.result", "worker.run"}, found)
        # Under an ordinary name too, and through the ledger.
        source = next(path for path in folder.glob("routing/valid/*.json") if loads(path.read_bytes())["envelope"]["kind"] == "routing.result")
        self.refused("synthetic_evidence_only", self.readiness.claim, self.with_one("rights_decided", source.read_bytes()), T1)

    def test_exposed_tasks_do_not_show_an_improvement(self) -> None:
        """The answers of the 50 historical tasks are public. A pass on them says nothing about fresh tasks."""
        exposed = (Path(__file__).parent / "fixtures/eval_request/valid/regression-first-pass.json").read_bytes()
        world = climbed(4)
        self.addCleanup(world.close)
        given = world.verdicts(5)
        item = next(item for _, item in EVERY if item["id"] == "fresh_task_improvement")
        for files in ([exposed], [RAW, exposed]):
            other = world.verdict(*place(item), files=files)
            self.refused("synthetic_evidence_only", world.readiness.claim, world.ask(5, given={**given, item["id"]: other}), T1)
        self.assertEqual(world.states(), "QQQQQU")

    def test_real_and_invented_sources_together_do_not_count(self) -> None:
        rehearsed = copy(matrix())
        rehearsed["envelope"]["subject"]["id"] = "synthetic:controls"
        self.refused("synthetic_evidence_only", self.readiness.claim, self.with_one("rights_decided", RAW, canonical(reseal(rehearsed))), T1)

    def test_the_observation_itself(self) -> None:
        scope = verdict_scope("core", DOMAIN, "rights_decided")
        twice = canonical(observation(scope, COMMITS["model"], [RAW], {"platform": NOTE}))
        for code, files, seen in (
            ("observation_out_of_scope", [], {"scope": "core_kernel_trust_boundaries"}),
            ("observation_out_of_scope", [], {"commit": "3" * 40}),
            ("observation_incomplete", [], {"sources": [digest("9")]}),
            ("observation_incomplete", [], {"sources": [sha256(RAW), digest("9")]}),
            ("observation_ambiguous", [RAW, twice], {"sources": [sha256(RAW)]}),
        ):
            self.refused(code, self.readiness.claim, self.with_one("rights_decided", *files, **seen), T1)

    def test_a_verdict_without_an_observation(self) -> None:
        given = self.world.verdicts(0)
        name, value = next(iter(given.items()))
        record = copy(self.world.store.records.get(value))
        record["envelope"]["inputs"] = [item for item in record["envelope"]["inputs"] if sha256(RAW) == item["digest"] or item["role"] != "artifact"]
        record["envelope"]["subject"]["id"] += ":bare"
        record["envelope"]["revision"] = 1
        bare = reseal(record)
        self.world.store.records.append(bare)
        self.refused("observation_missing", self.readiness.claim, self.world.ask(0, given={**given, name: bare["envelope"]["digest"]}), T1)

    def test_a_source_that_can_no_longer_be_read_ends_the_level(self) -> None:
        self.world.climb(0)
        kept = self.world.files.pop(sha256(RAW))
        self.assertEqual((self.world.states(), self.reasons(0)), ("LUUUUU", ["observation_incomplete"]))
        self.world.files[sha256(RAW)] = kept
        self.world.store.revoke(sha256(RAW))
        self.assertEqual(self.world.states(), "LUUUUU")

    def test_a_scorecard_outside_the_sources_does_not_count(self) -> None:
        self.world.climb(0)
        self.refused("observation_incomplete", self.readiness.claim,
                     self.with_one("comprehension_supervised", RAW, canonical(card()), sources=[sha256(RAW)]), T1)


class Platform(WithWorld):
    height = 5

    def test_another_machine_ends_what_was_shown_on_the_old_one(self) -> None:
        moved = {**PLATFORM, "hardware": digest("9")}
        self.assertEqual(self.world.states(platform=moved), "QQLLLL")
        found = self.world.look(platform=moved)
        self.assertEqual((found["effective_level"], found["levels"][2]["reasons"], found["platform"]), (1, ["hardware_changed"], moved))
        self.refused("not_qualified", self.readiness.require, "core", DOMAIN, 2, COMMITS, T1, moved)
        self.readiness.require("core", DOMAIN, 1, COMMITS, T1, moved)

    def test_another_model_ends_every_score(self) -> None:
        moved = {**PLATFORM, "model": digest("9")}
        self.assertEqual(self.world.states(platform=moved), "QLLLLL")
        self.assertEqual(self.world.look(platform=moved)["levels"][1]["reasons"], ["model_changed"])

    def test_not_saying_is_not_the_same_as_unchanged(self) -> None:
        self.assertEqual(self.world.states(platform=None), "QLLLLL")
        self.assertEqual(self.world.look(platform=None)["levels"][1]["reasons"], ["model_unknown"])
        self.assertEqual(self.world.states(platform={"model": PLATFORM["model"], "hardware": None}), "QQLLLL")
        self.refused("not_qualified", self.readiness.require, "core", DOMAIN, 5, COMMITS, T1)
        wrong: Any
        for wrong in ({}, {"model": None}, {**PLATFORM, "network": None}, [], "hardware"):
            self.refused("unknown_scope", self.readiness.status, "core", DOMAIN, COMMITS, T1, wrong)

    def test_any_changed_component_of_a_model_is_another_model(self) -> None:
        models = ModelWorld()
        self.addCleanup(models.close)
        first = build_digest(models.manifest()["payload"])
        used = {**PLATFORM, "model": first}
        world = ReadinessWorld()
        self.addCleanup(world.close)
        world.readiness.claim(world.ask(0, platform=used), T1)
        world.readiness.claim(world.ask(1, given=world.verdicts(1, seen={"platform": used}), platform=used), T1)
        self.assertEqual(world.states(platform=used)[:2], "QQ")
        for name in ("tokenizer.json", "adapter.safetensors", "quantizer.tar", "runtime.img", "weights-2.safetensors"):
            other = models.manifest(models.swap(models.payload(), name, b"changed"))
            with self.subTest(component=name):
                self.assertEqual(world.states(platform={**PLATFORM, "model": build_digest(other["payload"])})[:2], "QL")

    def test_a_claim_cannot_borrow_evidence_from_another_platform(self) -> None:
        moved = {"hardware": digest("9"), "model": digest("9")}
        for level, code in ((1, "model_changed"), (2, "hardware_changed")):
            world = climbed(level - 1)
            self.addCleanup(world.close)
            # The claim is honest, the evidence is old.
            given = world.verdicts(level)
            if level == 2:
                given["scorecard_supervised"] = world.verdict(*place(EVERY[9][1]), seen={"platform": moved})
                world.readiness.claim(world.ask(1, given=world.verdicts(1, seen={"platform": moved}), platform=moved), T1)
            self.refused(code, world.readiness.claim, world.ask(level, given=given, platform=moved), T1)

    def test_only_what_is_bound_moves(self) -> None:
        moved = {"hardware": digest("9"), "model": digest("9")}
        rows = self.readiness.requirements("core", DOMAIN, COMMITS, T1, moved)
        self.assertEqual({row["requirement"] for row in rows if row["state"] != "satisfied"},
                         {item["id"] for _, item in EVERY if item.get("binds")})
        self.assertEqual({row["state"] for row in rows}, {"satisfied", "hardware_changed", "model_changed"})

    def test_a_claim_of_the_first_schema_does_not_stand(self) -> None:
        world = ReadinessWorld()
        self.addCleanup(world.close)
        statement = world.ask(0)
        payload = {name: value for name, value in statement["record"]["payload"].items() if name not in ("platform", "criteria")}
        old = world.tell("owner", "readiness.claim", "policy_owner", statement["record"]["envelope"]["subject"]["id"], {**payload, "schema_version": "1.0.0"})
        self.refused("platform_not_stated", world.readiness.claim, old, T1)


class Controls(WithWorld):
    height = 1

    def claim_with(self, *files: bytes) -> Any:
        given = {**self.world.verdicts(2), "ci_controls": self.world.verdict(*place(next(i for _, i in EVERY if i["id"] == "ci_controls")), files=list(files))}
        return self.world.ask(2, given=given)

    def test_every_control_counts_by_itself(self) -> None:
        for control in range(1, 13):
            for status in ("FAILED", "NOT_ASSESSED"):
                self.refused("controls_not_passed", self.readiness.claim, self.claim_with(canonical(matrix(status, control))), T1)
        # A control that calls itself passed over a failed case.
        self.refused("controls_not_passed", self.readiness.claim, self.claim_with(canonical(matrix(case="FAILED"))), T1)
        same = copy(matrix())
        same["payload"]["controls"][3]["id"] = "c05"
        self.refused("controls_not_passed", self.readiness.claim, self.claim_with(canonical(reseal(same))), T1)
        self.assertEqual(self.world.states(), "QQUUUU")

    def test_the_matrix_must_be_there_once_and_about_this_commit(self) -> None:
        about = {"repository": CRITERIA["repositories"]["model"], "commit": COMMITS["model"], "adapter": "adapter:invented"}
        for code, files in (
            ("control_matrix_missing", [RAW]), ("control_matrix_ambiguous", [matrix(), matrix(limitations=["Other."])]),
            ("control_matrix_out_of_scope", [matrix(subject=None)]),
            ("control_matrix_out_of_scope", [matrix(subject={**about, "commit": "3" * 40})]),
            ("control_matrix_out_of_scope", [matrix(subject={**about, "repository": "github.com/fzkml/fzkml"})]),
        ):
            self.refused(code, self.readiness.claim, self.claim_with(*(item if isinstance(item, bytes) else canonical(item) for item in files)), T1)

    def test_a_failed_control_freezes_both_products(self) -> None:
        self.assertIsNone(control_alarm(matrix()))
        self.refused("unknown_kind", control_alarm, card())
        for level in range(2):
            self.readiness.claim(self.world.ask(level, "os"), T1)
        self.claim(2)
        broken = matrix("NOT_ASSESSED", 9)
        event = control_alarm(broken, ["arm:b", "arm:a", "arm:b"])
        assert event is not None
        self.assertEqual((event["level"], event["product"], event["arms"], event["evidence"]), (2, None, ["arm:a", "arm:b"], broken["envelope"]["digest"]))
        self.readiness.report(self.world.tell("reporter", EVENT, "qualification_reporter", self.world.name("event"), event), T1)
        self.assertEqual((self.world.states(), self.world.states("os")), ("QQFFFF", "QQFFFF"))
        self.assertEqual(self.world.look()["effective_level"], 1)  # Nobody had to roll anything back.
        self.assertEqual(set(self.readiness.isolated(T1)), {"arm:a", "arm:b"})


class Separation(WithWorld):
    def setUp(self) -> None:
        super().setUp()
        # Independent by appointment and not an author. Its controller also runs a producer and a verifier.
        self.world.register.appoint(self.world.appointment("rights_expert", tuple(sorted({DOMAIN, "governance"}))), T0)
        IDS["kin_producer"] = "ci:kin"
        self.addCleanup(IDS.pop, "kin_producer")
        for name, plane, role in (("ci:kin", "execution", "evidence_producer"), ("governance:kin2", "governance", "verifier")):
            self.world.authority.enroll(Principal(name, plane, frozenset({role}), "org-d", LATER), "kin_producer" if plane == "execution" else name, b"k" * 40, LATER)

    def test_whoever_ran_the_checks_cannot_review_the_claim(self) -> None:
        commits = {"model": HEAD, "product": COMMITS["product"]}
        given = self.world.decided(0, HEAD, by="kin_producer")
        review = self.world.reviewed(list(given.values()), by="rights_expert")
        self.assertEqual(self.world.register.assess(review, T1).outcome, "PASS")
        self.refused("reviewer_made_the_evidence", self.readiness.claim, self.world.ask(0, given=given, commits=commits, review=review), T1)
        self.readiness.claim(self.world.ask(0, given=given, commits=commits), T1)  # Another reviewer may.

    def test_whoever_verified_cannot_review_the_claim_either(self) -> None:
        given = self.world.verdicts(0)
        name, value = next(iter(given.items()))
        record = copy(self.world.store.records.get(value))
        record["payload"]["parties"] = ["governance:kin2"]
        record["envelope"]["subject"]["id"] += ":kin"
        record = reseal(record)
        self.world.store.records.append(record)
        given = {**given, name: record["envelope"]["digest"]}
        review = self.world.reviewed(list(given.values()), by="rights_expert")
        self.refused("reviewer_made_the_evidence", self.readiness.claim, self.world.ask(0, given=given, review=review), T1)
        self.readiness.claim(self.world.ask(0, given=given), T1)


class Automatic(WithWorld):
    height = 3

    def test_a_requirement_that_changes_its_meaning_ends_the_claims_on_it(self) -> None:
        other = copy(self.readiness.criteria)
        other["levels"][2]["requirements"][1]["issues"] = [99]
        changed = Readiness(self.world.register, self.world.verifier, other, self.world.files.get)
        found = changed.status("core", DOMAIN, COMMITS, T1, PLATFORM)["payload"]
        self.assertEqual("".join(item["state"][0] for item in found["levels"]), "QQLLUU")
        self.assertEqual(found["levels"][2]["reasons"], ["criteria_changed"])
        self.refused("criteria_changed", self.claim, 0, criteria=digest("1"))

    def test_a_degraded_evaluation_falls_back_by_itself_and_stays_down(self) -> None:
        before, after = card(), card(metrics={"critical_controls": {"supervised": "NOT_MET"}})
        event = alarm(before, after, ["arm:one"])
        assert event is not None
        self.readiness.report(self.world.tell("reporter", EVENT, "qualification_reporter", self.world.name("event"), event), T1)
        found = self.world.look()
        self.assertEqual((found["effective_level"], found["advancement"]), (0, "FROZEN"))
        self.refused("advancement_frozen", self.claim, 1)
        # Later good evidence does not lift the freeze. Only a reviewed resolution does.
        self.world.verdicts(1)
        self.assertEqual(self.world.look()["effective_level"], 0)

    def test_an_expired_decision_takes_everything_above_with_it(self) -> None:
        early = "2030-01-02T00:00:00Z"
        self.claim(1, expires_at=early)
        self.assertEqual(self.world.states(), "QQQQUU")
        self.assertEqual(self.world.states(now=early), "QLLLUU")
        found = self.world.look(now=early)["levels"]
        self.assertEqual((found[1]["reasons"], found[2]["reasons"]), (["claim_expired"], ["lower_level_not_qualified"]))


class Marks(ContractTest):
    def test_how_a_record_says_that_it_is_invented(self) -> None:
        plain = card()
        self.assertFalse(invented(plain))
        for change in ({"synthetic": True}, {"basis": "emulated"}, {"boundary": "mock"}, {"run": "practice:1"}):
            self.assertTrue(invented({**plain, "payload": {**plain["payload"], **change}}), change)
        # A mock stage, arm or model hides deeper in the record.
        for change in ({"mock": True}, {"backend": "mock"}, {"hardware": "mock"}, {"worker": {"boundary": "mock"}},
                       {"arms": [{"mock": False}, {"mock": True}]}, {"stages": {"queue": {"basis": "synthetic"}}}):
            self.assertTrue(invented({**plain, "payload": {**plain["payload"], **change}}), change)
        for change in ({"mock": False}, {"backend": "vllm"}, {"arms": [{"mock": False}]}, {"note": "mock"}, {"stages": {"queue": {"basis": "measured"}}}):
            self.assertFalse(invented({**plain, "payload": {**plain["payload"], **change}}), change)
        for change in ({"synthetic": False}, {"basis": "operational"}, {"boundary": "microvm"}, {"run": None}):
            self.assertFalse(invented({**plain, "payload": {**plain["payload"], **change}}), change)
        for kind in ("eval_request.regression", "eval_request.exposure", "evaluation_planning.assessment", "scorecard.specialist_report",
                     "specialization.adapter", "trial_replay.report"):
            self.assertTrue(invented({**plain, "envelope": {**plain["envelope"], "kind": kind}}), kind)
        for name in ("subject", "actor"):
            other = copy(plain)
            other["envelope"][name]["id"] = "synthetic:x"
            self.assertTrue(invented(other))
