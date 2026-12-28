"""Specialist practice cases (#163) go through the same replay (#146)."""

from fzkml_common import canonical, loads
from scorecard import specialist
from scorecard.practice import make
from support import ContractTest
from trial_replay import check_report
from trial_replay.plan import practice_task
from trial_replay.replay import _CLASSES
from trial_support import ABSTAIN, Trials


class Specialist(ContractTest):
    trials: Trials

    @classmethod
    def setUpClass(cls) -> None:
        cls.trials = Trials()
        cls.addClassCleanup(cls.trials.close)

    def test_every_case_is_made_again_from_its_name(self) -> None:
        for task in specialist.full_suite(3, 2):
            self.assertEqual(practice_task(task.id), task)
        self.assertLessEqual(set(specialist.ALL_SLICES), set(_CLASSES))

    def test_answers_are_judged_whole(self) -> None:
        # An even number asks for an answer. The third pair takes the evidence away, so number 5 asks for an abstention.
        asked, missing = specialist.make("rust_features", 3, 4), specialist.make("rust_features", 3, 5)
        self.assertTrue(loads(missing.answer.encode())["missing"])
        right = loads(asked.answer.encode())
        for task, text, wanted in (
            (asked, asked.answer, "correct"),
            (asked, canonical({**right, "citations": []}).decode(), "incorrect"),
            (asked, canonical({**right, "entities": ["other"]}).decode(), "incorrect"),
            (asked, canonical({"entities": [], "citations": [], "missing": ["leaf"]}).decode(), "abstained"),
            (asked, ABSTAIN, "abstained"),
            (asked, "[]", "invalid"),
            (missing, missing.answer, "correct"),
            (missing, asked.answer, "incorrect"),
        ):
            with self.subTest(text[:60]):
                done = self.trials.replay([task], {"alpha": {task.id: [self.trials.worlds["alpha"].step(text)]}})
                check_report(done.report, done.attempts)
                rows = {arm["id"]: arm["practice"] for arm in done.report["payload"]["arms"]}
                self.assertEqual({key for key, count in rows["alpha"].items() if count}, {wanted})
                self.assertEqual(rows["rules"]["abstained"], 1)

    def test_it_stays_practice(self) -> None:
        case, usual = specialist.make("os_evidence", 1, 0, "false_assumption"), make("routine_fix", 1)
        plan = self.trials.plan([case, usual])["payload"]
        self.assertEqual((plan["schema_version"], plan["synthetic"], plan["eligible_for_promotion"]), ("1.1.0", True, False))
        self.assertEqual(self.trials.plan([usual])["payload"]["schema_version"], "1.0.0")
