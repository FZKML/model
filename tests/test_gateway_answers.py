"""From a question to checked statements, or to a reason (#158). Invented repositories, a mock model."""

import contextlib
import io
import json
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

from answers_support import settled
from engineering_query.demo import CORE, OS, SUM, request
from engineering_support import CANARY, data, lines_of
from fzkml_common import ContractError, canonical, sha256
from gateway.__main__ import comparable, lines, main
from gateway.answering import _CONFLICTS, _STALE, _USABLE, Answer
from gateway.desk import Desk
from gateway.provider import ToolCall
from gateway.statements import Passage, read_statements
from support import copy, reseal

THERE = "pub fn checked_sum(a: u64, b: u64) -> Option<u64> {"
OTHERS = f"{OS}#item:kernel::checked_sum"


def said(*rows: tuple[str, str, str], **changes: Any) -> str:
    """A reply with one statement for each text, passage and quote."""
    return json.dumps({"schema_version": "1.0.0", "insufficient": False, "statements": [
        {"text": text, "quotes": [{"passage": passage, "text": quote}]} for text, passage, quote in rows
    ], **changes})


class StatementTest(unittest.TestCase):
    TEXT = "fn a_long_name() {\n    limit(64)\n}\nfn a_long_name() {"

    def setUp(self) -> None:
        cited = {"repository": CORE, "commit": "a" * 40, "tree": "b" * 40, "path": "src/a.rs", "blob": "c" * 40,
                 "span": [10, 13], "lines": sha256(self.TEXT.encode()), "symbol": "core::a_long_name"}
        self.passages = (
            Passage("p1", cited, "source:git_blob:" + "1" * 64, ("definition",), self.TEXT),
            Passage("p2", {**cited, "repository": OS, "span": [1, 1]}, "source:git_blob:" + "2" * 64, ("caller",),
                    "fn a_long_name() { other() }"),
        )

    def refused(self, code: str, *texts: str) -> None:
        for text in texts:
            with self.subTest(text[:60]), self.assertRaises(ContractError) as caught:
                read_statements(text, self.passages)
            self.assertEqual((caught.exception.code, str(caught.exception)), (code, code))

    def test_a_quote_gets_its_own_lines(self) -> None:
        (found,) = read_statements(said(("It calls limit with 64.", "p1", "    limit(64)\n}")), self.passages)
        self.assertEqual((found.quotes[0].lines, found.quotes[0].passage.citation["path"]), ((11, 12), "src/a.rs"))
        (first,) = read_statements(said(("It is named.", "p1", "fn a_long_name")), self.passages)
        self.assertEqual(first.quotes[0].lines, (10, 10))

    def test_a_quote_that_does_not_stand_there(self) -> None:
        self.refused(
            "quote_mismatch",
            said(("It is safe.", "p1", "fn a_safe_name()")),
            said(("Case counts.", "p1", "FN A_LONG_NAME()")),
            said(("Spaces count.", "p1", "limit( 64 )\n}")),
            # In the other project's passage, under the same name.
            said(("It calls other.", "p1", "{ other() }")),
            # One good statement does not carry a bad one.
            said(("It is named.", "p1", "fn a_long_name"), ("It returns.", "p1", "return 0;")),
        )
        self.refused("quote_too_short", said(("It has a brace.", "p1", "{")), said(("Spaces.", "p1", "        ")))
        self.refused("unknown_passage", said(("It is named.", "p3", "fn a_long_name")))

    def test_only_the_agreed_form_is_read(self) -> None:
        good = said(("It is named.", "p1", "fn a_long_name"))
        self.assertEqual(len(read_statements(good, self.passages)), 1)
        self.refused(
            "invalid_statements", "", "It is named.", f"```json\n{good}\n```", good + good, good[:-1], "[]",
            said(), said(("a", "p1", "fn a_long_name"), schema_version="2.0.0"),
            said(("a", "p1", "fn a_long_name"), tool="shell"), said(("a", "p0", "fn a_long_name")),
            said(("a", "p1", "fn a_long_name"), insufficient=True), '{"insufficient": true, "insufficient": false}',
            json.dumps({"schema_version": "1.0.0", "insufficient": False, "statements": [{"text": "a", "quotes": []}]}),
            said(*[("a", "p1", "fn a_long_name")] * 33), "\ud800",
        )
        self.refused("model_abstained", said(insufficient=True))

    def test_an_invented_number_or_name(self) -> None:
        self.refused(
            "statement_beyond_quote",
            said(("The limit is 65.", "p1", "    limit(64)")), said(("It is 64.5.", "p1", "    limit(64)")),
            said(("It calls free_all.", "p1", "    limit(64)")), said(("It is os::a_long_name.", "p1", "    limit(64)")),
        )
        # What this check cannot see, on purpose written down: the prose is wrong, and the quote is real.
        self.assertEqual(len(read_statements(said(("There is no limit of 64.", "p1", "    limit(64)")), self.passages)), 1)


class AnswerCase(unittest.TestCase):
    def desk(self, change: Callable[[Any], None] = lambda world: None) -> Desk:
        content = data()
        change(content)
        self.host = Desk(content)
        self.addCleanup(self.host.ledger.close)
        self.addCleanup(self.host.store.close)
        self.signed_in = self.host.session()
        return self.host

    def ask(self, question: str, symbol: str | None, core: str = "r1", base: str | None = None,
            *script: Any, query: dict[str, Any] | None = None, **changes: Any) -> Answer:
        self.host.provider.script = list(script)
        self.before = len(self.host.provider.seen), len(self.host.provider.calls)
        asked = self.host.question({**request(self.host, question, symbol, core, base), **(query or {})}, **changes)
        return self.host.answerer.answer(self.signed_in, asked)

    def calls(self) -> tuple[int, int]:
        """How often the provider saw a prompt and was asked to answer, for the last question."""
        seen, asked = self.before
        return len(self.host.provider.seen) - seen, len(self.host.provider.calls) - asked

    def abstained(self, reason: str, answer: Answer, calls: tuple[int, int] = (0, 0)) -> None:
        self.assertEqual((answer.mode, answer.reason, self.calls()), ("abstained", reason, calls))
        self.assertEqual((answer.statements, answer.passages), ((), ()))
        self.assertEqual(lines(answer)[0], f"abstained: {reason}")
        self.assertEqual(answer.record["envelope"]["decision"]["outcome"], "NO_DECISION")

    def resolved(self, answer: Answer) -> int:
        """Look every quote up in the files of the world, without the code that made it."""
        names = {(repository, commit): name for (repository, name), commit in self.host.commits.items()}
        count = 0
        for statement in answer.statements:
            for quote in statement.quotes:
                cited = quote.passage.citation
                file = lines_of(self.host.data, cited["path"], names[cited["repository"], cited["commit"]], cited["repository"])
                first, last = quote.lines
                self.assertIn(quote.text, "\n".join(file[first - 1 : last]))
                count += 1
        return count


class AnsweredTest(AnswerCase):
    """These share one host, because nothing in them changes it."""

    def setUp(self) -> None:
        kept = AnsweredTest.__dict__.get("kept")
        if kept is None:
            kept = settled(Desk(data()))
            AnsweredTest.kept = kept, kept.session()
            kept = AnsweredTest.kept
        self.host, self.signed_in = kept

    kept: Any = None

    def test_statements_with_quotes_that_resolve(self) -> None:
        answer = self.ask("affected", SUM)
        self.assertEqual((answer.mode, self.calls()), ("answered", (1, 1)))
        self.assertGreaterEqual(self.resolved(answer), 4)
        record = answer.record["payload"]
        self.assertEqual({row["support"] for row in record["statements"]}, {"not_checked"})
        used = record["tokens"]["used"]
        self.assertEqual(used["input_tokens"], record["tokens"]["prompt_limit"])
        self.assertIn("not checked", "\n".join(lines(answer)))

    def test_the_replay_record_has_no_text(self) -> None:
        answer = self.ask("definition", SUM)
        stored = canonical(answer.record).decode()
        cited = answer.statements[0].quotes[0].passage.citation
        for private in (cited["repository"], cited["path"], cited["commit"], "checked_sum", "worker:reader", "Option"):
            self.assertNotIn(private, stored)
        ledger = "".join(str(row[0]) for row in self.host.ledger.db.execute("SELECT CAST(body AS TEXT) FROM records"))
        self.assertNotIn("checked_add", ledger)
        self.assertNotIn(THERE, ledger + repr(answer))

    def test_the_same_symbol_in_two_projects(self) -> None:
        self.abstained("ambiguous_symbol", self.ask("definition", "checked_sum"))
        for symbol, repository in ((SUM, CORE), (OTHERS, OS)):
            answer = self.ask("definition", symbol)
            self.assertEqual({quote.passage.citation["repository"] for item in answer.statements for quote in item.quotes}, {repository})
            self.assertEqual(self.resolved(answer), 1)

    def test_bad_replies_show_nothing(self) -> None:
        for reason, reply in (
            ("quote_mismatch", said(("It wraps.", "p1", "a.wrapping_add(b)"))),
            ("invalid_statements", "It wraps on overflow."),
            ("model_abstained", said(insufficient=True)),
            ("malformed_reply", ToolCall("1", "shell", "{}")),
            ("provider_failed", RuntimeError("PRIVATE")),
        ):
            with self.subTest(reason):
                answer = self.ask("definition", SUM, "r1", None, reply, fallback="none")
                if reason == "malformed_reply":
                    reason = "unexpected_tool"
                self.abstained(reason, answer, (2, 1) if self.calls()[0] == 2 else (1, 1))
                self.assertNotIn("wrap", "\n".join(lines(answer)))

    def test_without_an_answer_the_evidence_may_be_shown_as_such(self) -> None:
        answer = self.ask("definition", SUM, "r1", None, "no", fallback="retrieval_only")
        self.assertEqual((answer.mode, answer.reason, answer.statements), ("retrieval_only", "invalid_statements", ()))
        shown = lines(answer)
        self.assertTrue(shown[0].startswith("retrieval_only"))
        self.assertIn("No model answered", shown[1])
        self.assertIn(THERE, "\n".join(shown))

    def test_conflicts_and_missing_support(self) -> None:
        for reason, question in (
            ("evidence_conflicts", ("regression", "half_even", "r2", "r1")),
            ("claim_contradicted", ("evidence", "claim:half-even-is-exact", "r1")),
            ("claim_not_supported", ("evidence", "claim:sum-hides-inputs", "r1")),
        ):
            with self.subTest(reason):
                # Not even the evidence, because it would look like a finding.
                self.abstained(reason, self.ask(*question, fallback="retrieval_only"))

    def test_a_stale_rule_is_shown_as_one(self) -> None:
        """A question about a change may be answered from it, but nobody may take it for a current one."""
        answer = self.ask("changes", "half_even", "r2", "r1")
        self.assertEqual(answer.mode, "answered")
        stale = [quote.passage for item in answer.statements for quote in item.quotes if "stale" in quote.passage.states]
        self.assertTrue(stale)
        self.assertIn("[stale", "\n".join(lines(answer)))
        prompt = [json.loads(item.text) for item in self.host.provider.calls[-1].messages if item.source]
        self.assertIn("stale", [state for passage in prompt for state in passage["states"]])

    def test_every_state_is_decided(self) -> None:
        """A state of evidence stops an answer unless it is known to be harmless, also one that is added later."""
        real = self.host.engine.ask

        def ask_with(state: str, role: str | None, question: str = "definition") -> Answer:
            def changed(*given: Any) -> Any:
                record = copy(real(*given))
                if record["payload"]["items"]:
                    record["payload"]["items"][0].update({"status": state, **({"role": role} if role else {})})
                return reseal(record)

            with mock.patch.object(self.host.engine, "ask", changed):
                return self.ask(question, SUM, fallback="retrieval_only")

        for state, role, reason in (
            ("contradicts", None, "evidence_conflicts"), ("pins_disagree", None, "evidence_conflicts"), ("conflicting_evidence", None, "evidence_conflicts"),
            ("evidence_expired", None, "evidence_stale"), ("superseded", None, "evidence_stale"),
            ("changed", "dependency", "evidence_stale"), ("disputed_by_someone", None, "evidence_state_unknown"),
        ):
            with self.subTest(state):
                self.abstained(reason, ask_with(state, role))
        self.assertFalse(_USABLE & (_STALE | _CONFLICTS))

    def test_what_was_not_established_is_shown(self) -> None:
        """The finding is put in here, because what the query can establish gets more over time."""
        real = self.host.engine.ask

        def ask(*given: Any) -> Any:
            record = copy(real(*given))
            record["payload"]["findings"] = [{"code": "no_test_found", "subject": None, "count": 1}]
            return reseal(record)

        with mock.patch.object(self.host.engine, "ask", ask):
            answer = self.ask("definition", SUM)
        self.assertEqual((answer.mode, answer.do_not_assume), ("answered", ("no_test_found",)))
        self.assertIn("Not established: no_test_found", lines(answer))
        prompt = self.host.provider.calls[-1].messages[1].text
        self.assertEqual(json.loads(prompt)["do_not_assume"], ["no_test_found"])

    def test_whole_passages_or_none(self) -> None:
        everything = self.ask("affected", SUM)
        needed = everything.record["payload"]["tokens"]["prompt_limit"]
        some = self.ask("affected", SUM, max_input_tokens=needed - 1)
        self.assertEqual((some.mode, some.record["payload"]["passages_left_out"]), ("answered", 1))
        self.assertIn("did not fit", lines(some)[-1])
        self.assertLess(some.record["payload"]["tokens"]["prompt_limit"], needed)
        given = {(row["source"], *row["span"]) for row in everything.record["payload"]["passages"]}
        self.assertLessEqual({(row["source"], *row["span"]) for row in some.record["payload"]["passages"]}, given)
        self.abstained("evidence_too_large", self.ask("definition", SUM, max_input_tokens=90))
        self.abstained("evidence_too_large", self.ask("definition", SUM, max_input_tokens=1))

    def test_what_the_caller_may_not_read(self) -> None:
        self.abstained("no_readable_answer", self.ask("definition", f"{CANARY}_budget", "r2"))
        self.ask("affected", SUM, "r2")
        prompts = "".join(item.text for call in self.host.provider.seen for item in call.messages)
        self.assertIn(THERE, json.loads(json.dumps(prompts)))
        self.assertNotIn(CANARY, prompts)

    def test_a_question_that_does_not_fit_the_session(self) -> None:
        self.abstained("caller_mismatch", self.ask("definition", SUM, query={"caller": "worker:other"}))
        self.abstained("purpose_mismatch", self.ask("definition", SUM, query={"purpose": "marketing"}))
        reader = self.host.question(request(self.host, "definition", SUM, "r1"))
        reader["query"]["destination"] = "reader"
        self.abstained("destination_not_allowed", self.host.answerer.answer(self.signed_in, reader))
        for broken in ({}, None, {**reader, "permission": "all"}):
            answer = self.host.answerer.answer(self.signed_in, broken)
            self.assertEqual((answer.mode, answer.record["payload"]["question"]), ("abstained", None))

    def test_the_same_question_is_answered_once(self) -> None:
        nonce = "f" * 32
        self.assertEqual(self.ask("definition", SUM, nonce=nonce).mode, "answered")
        self.abstained("already_answered", self.ask("definition", SUM, nonce=nonce))


class PermissionTest(AnswerCase):
    def test_no_right_to_put_it_before_a_model(self) -> None:
        def reading_only(world: Any) -> None:
            for grant in world["grants"]:
                grant["operations"] = ["retrieval"]
        self.desk(reading_only)
        self.abstained("no_readable_answer", self.ask("definition", SUM, fallback="retrieval_only"))

    def test_read_context_is_needed_for_exactly_this_evidence(self) -> None:
        desk = self.desk()
        genuine = desk.read
        other = desk.engine.ask(self.signed_in.access, {
            **request(desk, "definition", OTHERS, "r1"), "destination": "local_model"}, desk.now)
        with mock.patch.object(desk, "read", lambda evidence: genuine(other)):
            self.abstained("resource_mismatch", self.ask("definition", SUM))
        with mock.patch.object(desk, "read", lambda evidence: (genuine(evidence)[0], None)):
            self.assertEqual((self.ask("definition", SUM).mode, self.calls()), ("abstained", (0, 0)))

    def test_permissions_that_ran_out(self) -> None:
        desk = self.desk()
        desk.now = "2030-01-01T00:06:00Z"
        self.abstained("capability_expired", self.ask("definition", SUM))
        desk.now = "2030-12-31T00:00:01Z"
        self.abstained("no_readable_answer", self.ask("definition", SUM))

    def test_an_ended_lease(self) -> None:
        desk = self.desk()
        with desk.store.transaction():
            desk.broker._end(desk.lease, "REVOKED", "cancelled_by_governance", desk.now)
        self.abstained("lease_ended", self.ask("definition", SUM))


class WithdrawnTest(AnswerCase):
    """Something changes at each stage. Rights are lost for good, so each case has a host of its own."""

    def between(
        self, stage: str, event: Callable[[Desk], None], reason: str, calls: tuple[int, int], first: str | None = None,
    ) -> None:
        """The fallback asks for the evidence again, so it can find a second reason."""
        for fallback, wanted in (("none", first or reason), ("retrieval_only", reason)):
            desk = self.desk()
            happened: list[str] = []

            def watch(name: str, desk: Desk = desk, happened: list[str] = happened) -> None:
                if name == stage and not happened:
                    happened.append(name)
                    event(desk)

            desk.answerer.watch = watch
            answer = self.ask("definition", SUM, fallback=fallback)
            self.assertEqual(happened, [stage])
            self.abstained(wanted, answer, calls)
            self.assertNotIn("checked_sum", "\n".join(lines(answer)))

    def test_a_right_before_the_model(self) -> None:
        self.between("infer", lambda desk: desk.withdraw_right(CORE, "src/lib.rs"), "stale_answer", (0, 0), "rights_missing")

    def test_a_right_before_showing(self) -> None:
        self.between("render", lambda desk: desk.withdraw_right(CORE, "src/lib.rs"), "stale_answer", (1, 1))


class MovedTest(WithdrawnTest):
    test_a_right_before_the_model = None  # type: ignore[assignment]
    test_a_right_before_showing = None  # type: ignore[assignment]

    def test_a_revision_before_showing(self) -> None:
        self.between(
            "render", lambda desk: desk.workspace.withdraw(CORE, desk.commits[CORE, "r1"]), "stale_answer", (1, 1))

    def test_everything_stops_before_showing(self) -> None:
        self.between("render", lambda desk: desk.store.stop("incident:1"), "stale_answer", (1, 1))

    def test_ref_change_between_replay_and_output_is_seen(self) -> None:
        desk = self.desk()
        original = desk.engine.check
        replayed = []

        def move_after_check(*args: Any, **kwargs: Any) -> None:
            replayed.append(True)
            original(*args, **kwargs)
            if len(replayed) == 1:
                desk.workspace.refs.observe(CORE, "main", desk.commits[CORE, "r1"], set())

        with mock.patch.object(desk.engine, "check", move_after_check):
            answer = self.ask("definition", SUM)
        self.assertEqual(len(replayed), 2)
        self.abstained("stale_answer", answer, (1, 1))


class CommandTest(AnswerCase):
    def test_the_example(self) -> None:
        from gateway.__main__ import WORLD
        example = WORLD.parents[2] / "gateway/examples/question.json"
        out = io.StringIO()
        with mock.patch("sys.argv", ["gateway", "ask", str(example)]), contextlib.redirect_stdout(out):
            self.assertEqual(main(), 0)
        self.assertIn(THERE, out.getvalue())

    def test_a_question_that_cannot_be_read(self) -> None:
        err = io.StringIO()
        with mock.patch("sys.argv", ["gateway", "ask", "/nowhere"]), contextlib.redirect_stderr(err):
            self.assertEqual(main(), 2)
        self.assertEqual(err.getvalue(), "refused: unreadable_file\n")

    def test_typed_demo_pins_both_projects_and_keeps_withdrawn_evidence_out(self) -> None:
        out = io.StringIO()
        with mock.patch("sys.argv", ["gateway", "demo", "--typed"]), contextlib.redirect_stdout(out):
            self.assertEqual(main(), 0)
        result = json.loads(out.getvalue())
        shown = "\n".join(line for answer in result["answers"] for line in answer["shown"])
        self.assertIn("[verified fact]", shown)
        self.assertIn("synthetic/core@", shown)
        self.assertIn("synthetic/os@", shown)
        self.assertNotIn(CANARY, shown)
        after = result["something_happens_before_it_is_shown"]
        lost = [row["shown"] for row in after if "withdrawn" in row["event"]]
        self.assertTrue(lost)
        self.assertTrue(all(len(item) == 1 and item[0].startswith("abstained:") for item in lost))
        self.assertTrue(result["the_model_has_no_room_to_answer"][0].startswith("retrieval_only:"))

    def test_two_hosts_agree_on_everything_but_time(self) -> None:
        found = []
        for _ in range(2):
            settled(self.desk())
            found.append([comparable(self.ask("specifications", "half_even")), comparable(self.ask("definition", "checked_sum"))])
        self.assertEqual(found[0], found[1])


if __name__ == "__main__":
    unittest.main()
