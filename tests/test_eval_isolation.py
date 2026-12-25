"""Evaluator custody: who sees what, and what ends a run (#37)."""

import base64
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from eval_isolation import CHANNELS, Custody, Task, near_duplicate, similarity
from eval_isolation.similarity import carries
from eval_support import PEOPLE, PROTOCOL, RUN, SECRET, SET, TASKS, EvalWorld, person
from fzkml_common import ContractError, canonical, sha256, verify
from support import ContractTest, digest
from trust_support import LATER, T0

REWORDED = "Tell me: what colour is the synthetic zebra finch in the first invented story, please?"


class Case(ContractTest):
    def setUp(self) -> None:
        self.world = EvalWorld()
        self.addCleanup(self.world.close)
        self.custody = self.world.custody

    def last(self) -> tuple[str, str, str]:
        row = self.custody.db.execute("SELECT body FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        body = json.loads(row[0])
        return body["actor"], body["action"], body["result"]


class Custodian(Case):
    def test_the_store_stays_out_of_git(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "work"
            (root / ".git").mkdir(parents=True)
            (root / "deep").mkdir()
            self.refused("custody_inside_repository", Custody, root / "deep" / "x.db", self.world.authority, SECRET)
            self.assertFalse((root / "deep" / "x.db").exists())
        self.refused("custody_inside_repository", Custody, Path(__file__).parent / "x.db", self.world.authority, SECRET)

    def test_the_file_is_private(self) -> None:
        self.assertEqual(self.world.path.stat().st_mode & 0o777, 0o600)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.db"
            path.touch(mode=0o644)
            self.refused("custody_readable_by_others", Custody, path, self.world.authority, SECRET)
            self.refused("weak_secret", Custody, Path(folder) / "y.db", self.world.authority, b"s" * 31)
            Custody(Path(folder) / "z.db", self.world.authority, b"s" * 32).close()

    def test_history_cannot_be_edited(self) -> None:
        self.world.started()
        self.custody.deliver(self.world.ask("runner", "deliver", item=self.custody.handles(RUN)[0]), T0)
        for statement in ("DELETE FROM audit", "UPDATE tasks SET answer = ''", "DELETE FROM seen", "DELETE FROM flags"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.custody.db.execute(statement)


class Registration(Case):
    def test_the_commitment_shows_nothing_and_fixes_everything(self) -> None:
        record = verify(self.world.register())
        for task in TASKS:
            for text in (task.id, task.prompt, task.answer, task.canary):
                self.assertNotIn(f'"{text}', str(canonical(record)))
        changed = [TASKS[0], TASKS[1], type(TASKS[2])(**{**vars(TASKS[2]), "answer": f"a rasp {TASKS[2].canary}"})]
        other = EvalWorld()
        self.addCleanup(other.close)
        self.assertNotEqual(other.register(changed)["payload"]["root"], record["payload"]["root"])
        keyed = Custody(other.path.with_name("second.db"), other.authority, SECRET[::-1])
        self.addCleanup(keyed.close)
        other.custody.close()
        other.custody = keyed
        self.assertNotEqual(other.register()["payload"]["root"], record["payload"]["root"])

    def test_near_duplicates_are_refused(self) -> None:
        self.refused("near_duplicate", self.world.register, prior=[REWORDED])
        twin = type(TASKS[0])("t9", "research", REWORDED, "x canary-t9-4417093258", "canary-t9-4417093258")
        self.refused("near_duplicate", self.world.register, [*TASKS, twin])
        self.world.register()
        self.refused("near_duplicate", self.world.register, [twin], name="synthetic:set:2")

    def test_malformed_sets(self) -> None:
        task = vars(TASKS[0])
        kind = type(TASKS[0])
        self.refused("invalid_task_set", self.world.register, [])
        self.refused("invalid_task_set", self.world.register, [TASKS[0], TASKS[0]])
        self.refused("canary_missing", self.world.register, [kind(**{**task, "canary": "short", "answer": "short"})])
        self.refused("canary_missing", self.world.register, [kind(**{**task, "answer": "vermilion"}), TASKS[1]])
        self.refused("canary_missing", self.world.register, [
            kind(**{**task, "canary": "x" * 15, "answer": "x" * 15}), TASKS[1]])
        self.refused("canary_in_prompt", self.world.register, [
            kind(**{**task, "prompt": f"Hint: {task['canary']}"}), TASKS[1]])
        self.world.register()
        fresh = kind("t7", "research", "Something entirely unlike the others, with its own words throughout.",
                     "y canary-t7-4417093258", "canary-t7-4417093258")
        self.refused("already_registered", self.world.register, [fresh])


class Separation(Case):
    def test_nobody_scores_or_writes_for_their_own_side(self) -> None:
        self.world.register()
        self.refused("same_author_scoring", self.world.open, scorer="near_scorer")
        self.refused("same_author_scoring", self.world.open, by="near_custodian")
        other = EvalWorld()
        self.addCleanup(other.close)
        other.register(by="near_author")
        self.refused("same_author_scoring", other.open)

    def test_a_scorers_side_never_becomes_a_candidate_for_the_same_set(self) -> None:
        for name, role, controller in (("late_candidate", "candidate", "org-z"), ("other_scorer", "scorer", "org-r")):
            PEOPLE[name] = person(name.replace("_", "-"), role, controller)
            self.world.authority.enroll(PEOPLE[name], name, name.encode().ljust(32, b"-"), LATER)
        self.world.started()
        self.refused("same_author_scoring", self.world.open, run="synthetic:run:2", candidate="late_candidate", scorer="other_scorer")
        self.world.open(run="synthetic:run:3", candidate="stranger", scorer="other_scorer")

    def test_a_candidates_side_never_becomes_a_scorer_for_the_same_set(self) -> None:
        self.world.started()
        self.refused("same_author_scoring", self.world.open, run="synthetic:run:2", candidate="stranger", scorer="near_scorer")

    def test_one_person_holds_one_part(self) -> None:
        self.world.register()
        self.refused("identities_not_separate", self.world.open, runner="candidate")
        self.refused("identities_not_separate", self.world.open, runner="scorer")

    def test_unknown_sets_people_and_runs(self) -> None:
        self.refused("unknown_set", self.world.open)
        self.world.started()
        self.refused("already_registered", self.world.open, candidate="stranger")
        self.refused("unknown_run", self.custody.deliver, self.world.ask("runner", "deliver", run=None), T0)
        self.refused("unknown_run", self.custody.deliver, self.world.ask("runner", "deliver", run="synthetic:run:9"), T0)


class Running(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.started()
        self.items = self.custody.handles(RUN)

    def test_a_whole_run(self) -> None:
        for item in self.items:
            self.world.answer(item)
        record = verify(self.custody.close_run(self.world.ask("custodian", "close"), T0))
        payload = record["payload"]
        self.assertEqual((payload["status"], payload["graded"]), ("COMPLETE", 3))
        self.assertEqual(sorted(category for category, _ in self.custody.outcomes(RUN)), ["comprehension", "comprehension", "research"])
        self.assertEqual(self.custody.verify_audit(contains=payload["audit"]), 15)
        text = str(canonical(record))
        for secret in [*self.items, *(task.prompt for task in TASKS), *(task.canary for task in TASKS)]:
            self.assertNotIn(secret, text)

    def test_unfinished_tasks_stay_in_the_count(self) -> None:
        self.world.answer(self.items[0])
        self.assertEqual(sum(result is None for _, result in self.custody.outcomes(RUN)), 2)
        payload = self.custody.close_run(self.world.ask("custodian", "close"), T0)["payload"]
        self.assertEqual((payload["status"], payload["tasks"], payload["graded"]), ("INCOMPLETE", 3, 1))

    def test_a_task_arrives_without_its_answer(self) -> None:
        prompt = self.custody.deliver(self.world.ask("runner", "deliver", item=self.items[0]), T0)
        self.assertIn(prompt, {task.prompt for task in TASKS})
        for task in TASKS:
            self.assertFalse(carries(prompt, task.canary) or carries(prompt, task.answer))

    def test_handles_differ_between_runs(self) -> None:
        self.world.open(run="synthetic:run:2", candidate="stranger")
        self.assertFalse(set(self.items) & set(self.custody.handles("synthetic:run:2")))
        self.refused("unknown_item", self.custody.deliver, self.world.ask(
            "runner", "deliver", item=self.custody.handles("synthetic:run:2")[0]), T0)

    def test_a_request_names_the_set_of_its_run(self) -> None:
        self.refused("unknown_item", self.custody.deliver, self.world.ask(
            "runner", "deliver", item=self.items[0], set="synthetic:set:2"), T0)

    def test_steps_happen_once_and_in_order(self) -> None:
        item = self.items[0]
        self.refused("out_of_order", self.custody.submit, self.world.ask("candidate", "submit", "x", item=item), "x", T0)
        self.refused("out_of_order", self.custody.grade, self.world.ask("scorer", "grade", {"a": 1}, item=item), {"a": 1}, T0)
        self.world.answer(item)
        self.refused("step_repeated", self.custody.deliver, self.world.ask("runner", "deliver", item=item), T0)
        self.refused("step_repeated", self.custody.submit, self.world.ask("candidate", "submit", "y", item=item), "y", T0)
        self.refused("step_repeated", self.custody.grade, self.world.ask("scorer", "grade", {"b": 1}, item=item), {"b": 1}, T0)

    def test_a_request_covers_one_use_and_exact_content(self) -> None:
        request = self.world.ask("runner", "deliver", item=self.items[0])
        self.custody.deliver(request, T0)
        self.refused("request_replayed", self.custody.deliver, request, T0)
        request = self.world.ask("candidate", "submit", "x", item=self.items[0])
        self.refused("content_mismatch", self.custody.submit, request, "z", T0)
        self.refused("action_mismatch", self.custody.deliver, request, T0)
        self.refused("not_assigned", self.custody.submit, self.world.ask("sibling", "submit", "x", item=self.items[0]), "x", T0)

    def test_epoch_and_stop(self) -> None:
        self.refused("stale_policy_epoch", self.custody.deliver, self.world.ask(
            "runner", "deliver", item=self.items[0], epoch=7), T0)
        self.world.store.stop("synthetic:incident:1")
        self.refused("stopped", self.custody.deliver, self.world.ask("runner", "deliver", item=self.items[0]), T0)

    def test_seen_prompts_are_spent_for_everyone_on_that_side(self) -> None:
        self.custody.deliver(self.world.ask("runner", "deliver", item=self.items[0]), T0)
        self.refused("prompt_reused", self.world.open, run="synthetic:run:2", candidate="sibling")
        self.world.open(run="synthetic:run:2", candidate="stranger")

    def test_two_runs_opened_together_deliver_each_prompt_once(self) -> None:
        self.world.open(run="synthetic:run:2")
        first, second = (self.world.custody.handles(run) for run in (RUN, "synthetic:run:2"))
        for item in first:
            self.world.answer(item)
        for item in second:
            request = self.world.ask("runner", "deliver", item=item, run="synthetic:run:2")
            self.refused("prompt_reused", self.world.custody.deliver, request, T0)

    def test_a_runners_side_has_seen_what_it_delivered(self) -> None:
        self.world.register([Task("t9", "comprehension", "An entirely separate question about a lighthouse and its keeper?",
                                  "seven [canary-t9-4417093258]", "canary-t9-4417093258")], name="synthetic:set:9")
        self.world.open(run="synthetic:run:9", name="synthetic:set:9", candidate="stranger")
        item = self.world.custody.handles("synthetic:run:9")[0]
        self.world.custody.deliver(self.world.ask("runner", "deliver", item=item, run="synthetic:run:9", set="synthetic:set:9"), T0)
        self.refused("prompt_reused", self.world.open, run="synthetic:run:10", name="synthetic:set:9")

    def test_a_malformed_request_is_refused_and_the_store_still_works(self) -> None:
        for bad in ({}, {"record": None}, {"record": {}}, {"record": []}, None, []):
            with self.assertRaises(ContractError):
                self.world.custody.deliver(bad, T0)
            self.assertNotEqual(self.last()[2], "done")
        item = self.world.custody.handles(RUN)[0]
        self.world.custody.deliver(self.world.ask("runner", "deliver", item=item), T0)

    def test_nothing_happens_inside_a_callers_transaction(self) -> None:
        self.custody.db.execute("BEGIN")
        self.refused("inside_transaction", self.custody.deliver, self.world.ask("runner", "deliver", item=self.items[0]), T0)
        self.refused("inside_transaction", self.custody.scan, "log", [], T0)
        self.custody.db.execute("ROLLBACK")


class Answers(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.started()
        self.item = self.custody.handles(RUN)[0]
        self.custody.deliver(self.world.ask("runner", "deliver", item=self.item), T0)

    def void(self) -> None:
        self.assertEqual(self.custody.void_reasons(RUN), ["unapproved_answer_read"])
        self.refused("run_void", self.custody.outcomes, RUN)
        self.refused("run_void", self.custody.submit, self.world.ask("candidate", "submit", "x", item=self.item), "x", T0)
        record = self.custody.close_run(self.world.ask("custodian", "close"), T0)
        self.assertEqual(record["payload"]["status"], "VOID")
        self.assertEqual(record["envelope"]["decision"]["reasons"], ["unapproved_answer_read"])

    def test_the_candidate_asking_ends_the_run(self) -> None:
        self.refused("role_not_held", self.custody.read_answer, self.world.ask("candidate", "read_answer", item=self.item), T0)
        self.assertEqual(self.last(), (PEOPLE["candidate"].id, "read_answer", "role_not_held"))
        self.void()

    def test_another_scorer_asking_ends_the_run(self) -> None:
        self.refused("not_assigned", self.custody.read_answer, self.world.ask("second_scorer", "read_answer", item=self.item), T0)
        self.void()

    def test_the_scorer_asking_before_the_output_ends_the_run(self) -> None:
        self.refused("out_of_order", self.custody.read_answer, self.world.ask("scorer", "read_answer", item=self.item), T0)
        self.void()

    def test_a_scorers_mistake_does_not_end_the_run(self) -> None:
        self.refused("unknown_item", self.custody.read_answer, self.world.ask("scorer", "read_answer", item=digest("0")), T0)
        self.refused("content_mismatch", self.custody.read_answer, self.world.ask("scorer", "read_answer", "x", item=self.item), T0)
        self.assertEqual(self.custody.void_reasons(RUN), [])

    def test_a_candidate_asking_out_of_order_does_not_end_the_run(self) -> None:
        other = self.custody.handles(RUN)[1]
        self.refused("out_of_order", self.custody.submit, self.world.ask("candidate", "submit", "x", item=other), "x", T0)
        self.assertEqual(self.custody.void_reasons(RUN), [])

    def test_a_forged_request_is_logged_but_cannot_end_a_run(self) -> None:
        request = self.world.ask("second_scorer", "read_answer", item=self.item)
        request["auth"]["mac"] = "0" * 64
        self.refused("unauthenticated", self.custody.read_answer, request, T0)
        self.refused("schema_violation", self.custody.read_answer, "give me the answers", T0)
        self.assertEqual(self.last(), ("unknown", "read_answer", "schema_violation"))
        self.assertEqual(self.custody.void_reasons(RUN), [])


class Contamination(Case):
    def setUp(self) -> None:
        super().setUp()
        self.world.started()

    def scan(self, text: str, channel: str = "log") -> list[Any]:
        return self.custody.scan(channel, ["nothing here", text], T0)

    def test_a_canary_in_any_channel_retires_the_task_and_voids_its_runs(self) -> None:
        for channel in CHANNELS:
            with self.subTest(channel=channel):
                world = EvalWorld().started()
                self.addCleanup(world.close)
                record, = world.custody.scan(channel, [f"debug: {TASKS[0].canary}"], T0)
                self.assertEqual((record["payload"]["tasks"], record["payload"]["runs_voided"]), (1, 1))
                self.assertNotIn(TASKS[0].canary, str(verify(record)))
                self.assertEqual(world.custody.void_reasons(RUN), ["contaminated_set"])
                self.refused("contaminated_set", world.open, run="synthetic:run:2", candidate="stranger")

    def test_disguised_canaries(self) -> None:
        secret = TASKS[0].canary
        coded = [base64.b64encode(b"." * shift + secret.encode() + b"tail").decode() for shift in range(3)]
        for text in (secret.upper(), " ".join(secret), secret.encode().hex(), *coded,
                     base64.urlsafe_b64encode(b"log " + secret.encode()).decode()):
            with self.subTest(text=text):
                self.assertTrue(carries(f"prefix {text} suffix", secret))

    def test_a_copied_prompt(self) -> None:
        self.assertEqual(self.scan(REWORDED, "agent_prompt"), [])
        self.assertEqual(len(self.scan(REWORDED, "public_git")), 1)

    def test_an_answer_that_lost_its_canary(self) -> None:
        found = "It turned out to be a brass spokeshave all along."
        for channel in ("agent_prompt", "log", "telemetry"):  # A right answer is not a leak here.
            self.assertEqual(self.scan(found, channel), [])
        for channel in ("public_git", "retrieval_index", "memory", "training_corpus"):
            self.assertEqual(len(self.scan(found, channel)), 1, channel)
            self.assertEqual(self.scan("The paint was vermilion.", channel), [])  # Too common to tell.

    def test_a_prompt_inside_a_long_document(self) -> None:
        filler = " ".join(f"word{index}" for index in range(400))
        self.assertEqual(len(self.scan(f"{filler} {TASKS[1].prompt} {filler}", "memory")), 1)

    def test_the_threshold_is_included(self) -> None:
        # Ten five-word spans each, of which exactly four or three are shared.
        text = [f"a{index}" for index in range(14)]
        for shared, expected in ((8, True), (7, False)):
            other = text[:shared] + [f"b{index}" for index in range(14 - shared)]
            self.assertEqual(near_duplicate(" ".join(text), " ".join(other)), expected)

    def test_short_secrets_are_not_searched_for_in_base64(self) -> None:
        self.assertFalse(carries("xx" + base64.b64encode(b"abc").decode() + "xx", "abc"))
        secret = "~~~???~~~???~~~a"
        self.assertTrue(carries(base64.b64encode(secret.encode()).decode(), secret))
        self.assertTrue(carries(base64.urlsafe_b64encode(secret.encode()).decode(), secret))

    def test_ordinary_text_is_clean(self) -> None:
        self.assertEqual(self.scan("12 checks passed. The harbour module compiled without warnings."), [])
        self.assertEqual(self.last(), ("scanner", "scan", "clean"))
        self.assertEqual(self.custody.void_reasons(RUN), [])
        self.refused("unknown_channel", self.custody.scan, "rumour", [], T0)

    def test_a_replacement_set_starts_clean(self) -> None:
        self.scan(TASKS[0].canary)
        fresh = type(TASKS[0])("n1", "research", "Describe how the fourth fictional lighthouse keeper repaired the lens.",
                               "with wax canary-n1-4417093258", "canary-n1-4417093258")
        record = self.world.register([fresh], name="synthetic:set:2", rotation=2, replaces=SET)
        self.assertEqual((record["payload"]["rotation"], record["payload"]["replaces"]), (2, SET))
        self.world.open(run="synthetic:run:2", name="synthetic:set:2")

    def test_similarity(self) -> None:
        self.assertEqual((similarity("", "a b c"), similarity("", "--")), (0, 0))
        self.assertEqual(similarity("one two", "ONE, two!"), 100)
        self.assertTrue(near_duplicate(TASKS[0].prompt, REWORDED))
        self.assertFalse(near_duplicate(TASKS[0].prompt, TASKS[1].prompt))
        self.assertFalse(carries("anything", "--"))


class Audit(Case):
    def test_every_step_and_refusal_is_chained(self) -> None:
        self.world.started()
        self.assertEqual(self.custody.verify_audit(), 2)
        head = self.custody.audit_head()
        self.refused("audit_truncated", self.custody.verify_audit, contains=digest("0"))
        self.custody.db.execute("DROP TRIGGER audit_no_update")
        self.custody.db.execute("DROP TRIGGER audit_no_delete")
        self.custody.db.execute("DELETE FROM audit WHERE seq = 2")
        self.refused("audit_truncated", self.custody.verify_audit, contains=head)
        self.custody.db.execute("UPDATE audit SET body = CAST(replace(CAST(body AS TEXT), 'done', 'gone') AS BLOB)")
        self.refused("audit_broken", self.custody.verify_audit)

    def test_entries_name_their_target(self) -> None:
        self.world.started()
        rows = self.custody.db.execute("SELECT body FROM audit ORDER BY seq").fetchall()
        self.assertEqual([json.loads(row[0])["target"] for row in rows], [SET, RUN])

    def test_a_resealed_entry_is_noticed(self) -> None:
        self.world.started()
        self.custody.db.execute("DROP TRIGGER audit_no_update")
        body = self.custody.db.execute("SELECT body FROM audit WHERE seq = 1").fetchone()[0].replace(b"done", b"gone")
        self.custody.db.execute("UPDATE audit SET body = ?, digest = ? WHERE seq = 1", (body, sha256(body)))
        self.refused("audit_broken", self.custody.verify_audit)

    def test_a_removed_middle_entry_is_noticed(self) -> None:
        self.world.started()
        self.custody.scan("log", [], T0)
        self.custody.db.execute("DROP TRIGGER audit_no_delete")
        self.custody.db.execute("DELETE FROM audit WHERE seq = 2")
        self.refused("audit_broken", self.custody.verify_audit)

    def test_the_historical_tasks_are_exposed(self) -> None:
        record = verify(self.custody.exposure("historical:agent-03", 50, None, 0, T0))
        self.assertEqual(record["payload"]["permitted_use"], "regression_only")
        self.assertEqual(PROTOCOL, digest("5"))
