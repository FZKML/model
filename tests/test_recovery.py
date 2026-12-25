"""Historical reconciliation rules (#3)."""

from gen.recovery import SPACE, saved_history, tables
from support import ContractTest, copy, digest, reseal

from fzkml_common import ContractError, sha256
from recovery import (
    DISTINCT,
    History,
    Submission,
    assess,
    compare_files,
    compare_tables,
    read_batch,
    read_sidecar,
    reconcile_agents,
    resolve_label,
    screen,
)


class Batches(ContractTest):
    def test_replay_and_repacking_add_nothing(self):
        history, batch = History(), read_batch(SPACE, tables())
        self.assertEqual(history.absorb(batch), {"new": 3, "duplicate": 0, "conflicting": 0})
        repacked = {
            name: (key, list(reversed(rows))) for name, (key, rows) in reversed(tables().items())
        }
        again = read_batch(SPACE, repacked)
        self.assertEqual(again.digest, batch.digest)
        self.assertEqual(history.absorb(again), {"new": 0, "duplicate": 3, "conflicting": 0})
        self.assertEqual((len(history.rows), len(history.batches)), (3, 1))

    def test_changed_byte_conflicts_and_keeps_the_first_value(self):
        history = History()
        history.absorb(read_batch(SPACE, tables()))
        before = dict(history.rows)
        changed = tables()
        changed["sources"][1][0]["title"] = "onE"
        batch = read_batch(SPACE, changed)
        for _ in range(2):  # the conflict is reported each time and recorded once
            self.assertEqual(history.absorb(batch)["conflicting"], 1)
        self.assertEqual(history.rows, before)
        self.assertEqual([c["code"] for c in history.conflicts], ["content_changed"])

    def test_same_key_twice_in_one_batch(self):
        doubled = {
            "sources": ("id", [{"id": "S", "v": 1}, {"id": "S", "v": 1}, {"id": "S", "v": 2}])
        }
        self.assertEqual(
            History().absorb(read_batch(SPACE, doubled)),
            {"new": 1, "duplicate": 1, "conflicting": 1},
        )

    def test_same_label_in_another_project_is_a_different_row(self):
        history = History()
        history.absorb(read_batch(SPACE, tables()))
        self.assertEqual(history.absorb(read_batch("OTHER", tables()))["new"], 3)
        claimed = history.absorb(read_batch(SPACE, {}), {"S-1": "OTHER/S-1"})
        self.assertEqual(claimed["conflicting"], 1)
        self.assertEqual(history.conflicts[-1]["code"], "cross_project_alias")

    def test_restricted_and_transport_tables_are_never_read(self):
        def explode():
            raise AssertionError("restricted rows were read")
            yield

        batch = read_batch(
            SPACE,
            {"Evaluator-Only_Answers": ("id", explode()), "connection-test": ("id", explode())},
        )
        self.assertEqual(set(batch.excluded.values()), {"restricted", "transport"})
        self.assertEqual(batch.size, 0)

    def test_screening_reads_every_spelling(self):
        for name, route in {
            "AnswerKey.csv": "restricted",
            "held-out tasks": "restricted",
            "01_evaluator_only.json": "restricted",
            "ModelAnswers.json": "restricted",
            "GradingRubric.pdf": "restricted",
            "SolutionKey.xlsx": "restricted",
            "EvaluatorNotes.md": "restricted",
            "heldOutTasks": "restricted",
            "HeldoutSet.csv": "restricted",
            "heldoutset.csv": "restricted",
            "HELD.OUT": "restricted",
            "HoldOUT2": "restricted",
            "modelanswers": "restricted",
            "MODELSolutions": "restricted",
            "\uff21nswers": "restricted",
            "ConnectionTest.json": "transport",
            "threshold outcomes": "research",
            "withheld output": "research",
            "UpgradingNotes": "research",
            "IssueResolution": "research",
            "ping.txt": "transport",
            "issue_resolution": "research",
            "namespace_mapping": "research",
        }.items():
            self.assertEqual(screen(name), route, name)

    def test_partial_or_unkeyed_input_is_refused(self):
        full = {"sources": 2, "evidence": 1}
        self.assertEqual(read_batch(SPACE, tables(), full).size, 3)
        self.refused("partial_batch", read_batch, SPACE, tables(), {**full, "evidence": 2})
        self.refused("partial_batch", read_batch, SPACE, tables(), {**full, "rights": 1})
        self.refused("missing_row_key", read_batch, SPACE, {"a": ("id", [{"id": " "}])})
        self.refused("missing_namespace", read_batch, "", {})


class Baseline(ContractTest):
    def test_missing_evidence_is_not_zero(self):
        rows = {
            r["item"]: r["status"]
            for r in assess(
                {"unread": 5, "empty": 5, "same": 5},
                {"unread": None, "empty": 0, "same": 5, "extra": 1},
            )
        }
        self.assertEqual(
            rows,
            {
                "unread": "missing_evidence",
                "empty": "contradicted",
                "same": "confirmed",
                "extra": "not_in_baseline",
            },
        )

    def test_a_label_needs_one_original_in_its_own_namespace(self):
        def seen(space, revision=None, mark="a"):
            return {
                "namespace": space,
                "label": "C9",
                "revision": revision,
                "digest": digest(mark) if revision else None,
            }

        foreign = resolve_label("C9", SPACE, [seen("other", "r1")])
        self.assertEqual(
            (foreign["status"], foreign["unrelated_namespaces"]), ("unresolved", ["other"])
        )
        self.assertEqual(resolve_label("C9", SPACE, [seen(SPACE)])["status"], "unresolved")
        self.assertEqual(resolve_label("C9", SPACE, [seen(SPACE, "r1")])["status"], "resolved")
        both = [seen(SPACE, "r1"), seen(SPACE, "r2", "b")]
        self.assertEqual(resolve_label("C9", SPACE, both)["status"], "conflicting")


class Resuming(ContractTest):
    def test_a_saved_history_goes_on_where_it_stopped(self):
        history = History.load(saved_history())
        before = history.save()
        self.assertEqual(before, saved_history()["payload"])
        counts = history.absorb(read_batch(SPACE, tables()))
        self.assertEqual(counts, {"new": 0, "duplicate": 3, "conflicting": 0})
        self.assertEqual(history.save(), before)

    def test_interruption_between_any_two_batches(self):
        names = ("one", "two", "three")
        batches = [read_batch(name, tables()) for name in names]
        whole = History()
        for batch in batches:
            whole.absorb(batch)
        for stop in range(len(batches)):
            history = History()
            for batch in batches[:stop]:
                history.absorb(batch)
            record = copy(saved_history())
            record["payload"] = history.save()
            resumed = History.load(reseal(record))
            for batch in batches:  # Nobody has to know where it stopped.
                resumed.absorb(batch)
            self.assertEqual(resumed.save(), whole.save())

    def test_a_damaged_history_is_refused(self):
        record = copy(saved_history())
        record["payload"]["rows"].pop()
        self.refused("digest_mismatch", History.load, record)
        record = copy(saved_history())
        record["payload"]["rows"].append({**record["payload"]["rows"][0], "digest": digest("b")})
        self.refused("row_repeated", History.load, reseal(record))


class Package(ContractTest):
    FILES = {f"file-{n:02}.csv": f"content {n}".encode() for n in range(18)}

    def listed(self, files=None):
        return read_sidecar("".join(
            f"{sha256(data)[7:]}  {name}\n" for name, data in (files or self.FILES).items()
        ))

    def check(self, files, listed=None, expected=18):
        found = compare_files(listed or self.listed(), files, files.__getitem__, expected)
        odd = {file["name"]: file["status"] for file in found["files"] if file["status"] != "matched"}
        return found["status"], odd

    def test_all_eighteen_match(self):
        self.assertEqual(self.check(self.FILES), ("verified", {}))

    def test_every_difference_is_named(self):
        name = "file-03.csv"
        self.assertEqual(self.check({**self.FILES, name: b"x"}), ("contradicted", {name: "changed"}))
        fewer = {key: data for key, data in self.FILES.items() if key != name}
        self.assertEqual(self.check(fewer), ("incomplete", {name: "missing"}))
        self.assertEqual(self.check({**self.FILES, "new": b""}), ("incomplete", {"new": "unlisted"}))
        # The list itself is one short, and all that is left matches.
        self.assertEqual(self.check(fewer, self.listed(fewer)), ("incomplete", {}))
        self.assertEqual(compare_files({}, [], self.FILES.__getitem__)["status"], "incomplete")

    def test_unreadable_and_restricted_files_are_not_confirmed(self):
        def read(name):
            if name == "Answer Key.csv":
                raise AssertionError("a restricted file was read")
            raise ContractError("access_denied")

        files = {"Answer Key.csv": b"1", "notes.txt": b"2"}
        found = compare_files(self.listed(files), files, read)
        self.assertEqual(
            (found["status"], [file["status"] for file in found["files"]]),
            ("incomplete", ["restricted", "unreadable"]),
        )

    def test_a_bad_list_is_refused(self):
        good = "0" * 64
        for text in ("x  a", f"{good} a", f"{good[1:]}  a", f"{good}  ", "a comment"):
            self.refused("invalid_checksum_line", read_sidecar, text)
        for text in (f"{good}  a\n{good}  a", f"{good}  a "):
            self.refused("ambiguous_name", read_sidecar, text)
        self.assertEqual(read_sidecar(f"\ufeff{good.replace('0', 'A')} *a b\r\n\n"), {"a b": digest("a")})

    def staged(self, change=None):
        sizes = (40, 40, 40, 40, 40, 40, 6, 6, 6)
        body = {
            f"table_{n}": ("id", [{"id": f"{n}-{row}", "text": "t"} for row in range(size)])
            for n, size in enumerate(sizes, 1)
        }
        if change:
            change(body)
        return read_batch(SPACE, body)

    def test_nine_pairs_with_258_rows(self):
        found = compare_tables(self.staged(), self.staged(), expected=9)
        self.assertEqual((found["status"], found["matched_rows"], len(found["tables"])), ("verified", 258, 9))

    def test_differences_are_named_by_key(self):
        cases = {
            "changed": lambda body: body["table_1"][1][0].update(text="T"),
            "only_original": lambda body: body["table_1"][1].pop(0),
            "only_staged": lambda body: body["table_1"][1].append({"id": "new", "text": "t"}),
            "repeated": lambda body: body["table_1"][1].append({"id": "1-0", "text": "t"}),
        }
        for field, change in cases.items():
            with self.subTest(field):
                found = compare_tables(self.staged(), self.staged(change), expected=9)
                self.assertEqual((found["status"], found["matched_rows"]), ("contradicted", 218))
                self.assertEqual(found["tables"][0][field], ["new" if field == "only_staged" else "1-0"])

    def test_a_missing_or_excluded_table_is_not_verified(self):
        found = compare_tables(self.staged(), self.staged(lambda body: body.pop("table_9")), expected=9)
        self.assertEqual((found["status"], found["tables"][-1]["status"]), ("contradicted", "unpaired"))
        fewer = self.staged(lambda body: body.pop("table_9"))
        self.assertEqual(compare_tables(fewer, fewer, expected=9)["status"], "incomplete")
        more = self.staged(lambda body: body.update(answers=("id", [])))
        self.assertEqual(compare_tables(self.staged(), more, expected=9)["status"], "incomplete")
        self.refused("namespace_mismatch", compare_tables, self.staged(), read_batch("OTHER", tables()))


def submission(name, character, **changes):
    options = {"namespace": SPACE, "agent": name, "revision": "1", "digest": digest(character)}
    return Submission(**{**options, **changes})


class Agents(ContractTest):
    FOUR = [submission(name, character) for name, character in zip(DISTINCT, "abcd", strict=True)]

    def codes(self, *items, **options):
        return [question["code"] for question in reconcile_agents(items, **options)["questions"]]

    def test_the_four_submitters_stay_apart(self):
        found = reconcile_agents([*self.FOUR, *self.FOUR])
        self.assertEqual([agent["agent"] for agent in found["agents"]], list(DISTINCT))
        self.assertTrue(all(len(agent["submissions"]) == 1 for agent in found["agents"]))
        self.assertEqual((found["questions"], found["not_found"]), ([], []))
        self.assertEqual(reconcile_agents(self.FOUR[:2])["not_found"], ["Gemini", "Perplexity"])

    def test_nobody_can_merge_them(self):
        for claim in (("Agent 02", "Agent 03"), ("Gemini", "Perplexity"), ("Agent 02", "Gemini")):
            found = reconcile_agents(self.FOUR, [(SPACE, *claim)])
            self.assertEqual([q["code"] for q in found["questions"]], ["distinct_agents_claimed_same"])
            self.assertEqual(len(found["agents"]), 4)
        self.refused("unknown_agent", reconcile_agents, self.FOUR, [(SPACE, "Agent 02", "Agent 04")])

    def test_equal_content_is_a_question(self):
        copied = submission("Agent 03", "a")
        self.assertEqual(self.codes(self.FOUR[0], copied), ["shared_content"])
        asset = frozenset({"bytes:1"})
        self.assertEqual(
            self.codes(submission("Gemini", "c", assets=asset), submission("Perplexity", "d", assets=asset)),
            ["shared_content"],
        )

    def test_spelling_and_namespace_are_questions(self):
        self.assertEqual(self.codes(self.FOUR[0], submission("agent-2", "e")), ["similar_label"])
        self.assertEqual(self.codes(self.FOUR[0], submission("Agent 20", "e")), [])
        self.assertEqual(
            self.codes(self.FOUR[0], submission("Agent 02", "e", namespace="OTHER")), ["label_in_another_namespace"]
        )
        found = reconcile_agents([submission("Gemini 01", "a"), submission("Perplexity 01", "b")])
        self.assertEqual(found["not_found"], ["Agent 02", "Agent 03"])

    def test_a_wave_is_only_quoted(self):
        def wave(*waves):
            items = [submission("Gemini", "c", revision=str(n), wave=w) for n, w in enumerate(waves)]
            agent = reconcile_agents([*items, submission("Agent 02", "a", wave="1")])["agents"][1]
            return agent["wave"], agent["wave_status"]

        self.assertEqual(wave(None), (None, "not_stated"))
        self.assertEqual(wave("2", None), ("2", "stated"))
        self.assertEqual(wave("2", "3"), (None, "conflicting"))

    def test_one_revision_with_two_contents(self):
        self.assertEqual(self.codes(self.FOUR[0], submission("Agent 02", "f")), ["revision_conflict"])
        for missing in ({"namespace": ""}, {"agent": " "}, {"revision": ""}, {"digest": ""}):
            self.refused("incomplete_submission", reconcile_agents, [submission("Gemini", "a", **missing)])
