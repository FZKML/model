"""Historical reconciliation rules (#3)."""

from gen.recovery import SPACE, tables
from support import ContractTest, digest

from recovery import History, assess, read_batch, resolve_label, screen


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
