"""What a withdrawn source would take out of the register (#4)."""

from copy import deepcopy

from register_support import confirmed, profile, register, staging
from support import ContractTest, digest

from recovery.batches import row_digest
from register import plan, retraction, retraction_report

RESOURCE, EVIDENCE = "Synthetic tab 01", "Synthetic tab 02"


class Retraction(ContractTest):
    """Three resources, each with one row of evidence, all written by an import."""

    def setUp(self):
        self.layout, rows = profile(), staging()
        self.register = register()
        self.imported = {}
        for name, tab in (("table_1", RESOURCE), ("table_2", EVIDENCE)):
            for values in rows[name][:3]:
                key = next(iter(values.values()))
                self.register.rows[tab][key] = values
                self.imported[name, key] = row_digest(values)
        self.pairs = [[("table_1", f"table_1-{n}-0"), ("table_2", f"table_2-{n}-0")] for n in range(3)]

    def run_(self, *rows, owner=True, **changes):
        before = deepcopy(self.register)
        options = {"candidates": [self.register], "imported": self.imported, **changes}
        result = retraction(self.layout, rows, owner=confirmed(self.layout) if owner else None, **options)
        self.assertEqual(self.register, before)  # Never writes.
        return result

    def only(self, *rows, **changes):
        result = self.run_(*rows, **changes)
        return result["status"], [(row["outcome"], row["reason"]) for row in result["rows"]], result["blockers"]

    def test_untouched_rows_can_go(self):
        result = self.run_(*self.pairs[0], *self.pairs[1])
        self.assertEqual((result["status"], [row["outcome"] for row in result["rows"]]), ("ready", ["retract"] * 4))
        self.assertEqual(result["rows"][0]["previous"], self.imported["table_1", "table_1-0-0"])
        self.assertEqual(self.run_(*self.pairs[0], *self.pairs[0]), self.run_(*reversed(self.pairs[0])))

    def test_evidence_that_would_lose_its_resource_waits_for_a_person(self):
        self.assertEqual(self.only(self.pairs[0][0]), (
            "blocked", [("retract", "source_withdrawn"), ("pending", "resource_withdrawn")], ["evidence_without_resource"]))
        self.assertEqual(self.only(self.pairs[0][1])[0], "ready")  # The resource can stay without it.

    def test_a_row_that_a_person_edited_stays(self):
        self.register.rows[EVIDENCE]["table_2-0-0"] = {**self.register.rows[EVIDENCE]["table_2-0-0"], "evidence_field_03": "mine"}
        self.assertEqual(self.only(self.pairs[0][1]), ("blocked", [("conflicting", "register_was_edited")], ["conflicts_present"]))

    def test_evidence_keeps_a_resource_that_stays(self):
        self.register.rows[RESOURCE]["table_1-0-0"] = {**self.register.rows[RESOURCE]["table_1-0-0"], "resource_field_03": "mine"}
        self.assertEqual(self.only(self.pairs[0][0])[1], [("conflicting", "register_was_edited")])

    def test_a_row_that_no_import_wrote_stays(self):
        del self.imported[self.pairs[0][1]]
        self.assertEqual(self.only(self.pairs[0][1])[1], [("conflicting", "not_written_by_an_import")])
        self.register.owners[EVIDENCE, "table_2-1-0"] = "OTHER"
        self.assertEqual(self.only(self.pairs[1][1])[1], [("conflicting", "key_owned_by_another_namespace")])

    def test_rows_that_are_not_there(self):
        self.assertEqual(self.only(("table_1", "never")), ("ready", [("gone", "never_imported")], []))
        del self.register.rows[EVIDENCE]["table_2-0-0"]
        self.assertEqual(self.only(self.pairs[0][1]), ("ready", [("gone", "already_removed")], []))
        self.assertEqual(self.only(("table_x", "key")), ("blocked", [("rejected", "unknown_table")], ["unknown_table"]))

    def test_old_names(self):
        self.layout = profile(aliases=[{"table": "table_1", "legacy": "old", "canonical": "table_1-0-0"}])
        self.register.rows[EVIDENCE]["table_2-0-0"]["evidence_field_02"] = "old"
        self.imported[self.pairs[0][1]] = row_digest(self.register.rows[EVIDENCE]["table_2-0-0"])
        self.assertEqual(self.only(("table_1", "old"))[1], [("retract", "source_withdrawn"), ("pending", "resource_withdrawn")])
        self.register.rows[RESOURCE]["old"] = self.register.rows[RESOURCE]["table_1-0-0"]
        self.assertEqual(self.only(self.pairs[0][0])[1][0], ("conflicting", "legacy_key_in_register"))

    def test_withdrawn_evidence_under_its_old_name_is_listed_once(self):
        self.layout = profile(aliases=[{"table": "table_2", "legacy": "old", "canonical": "table_2-0-0"}])
        rows = self.register.rows[EVIDENCE]
        rows["old"] = rows.pop("table_2-0-0")
        self.assertEqual(self.only(*self.pairs[0])[1], [("retract", "source_withdrawn"), ("conflicting", "legacy_key_in_register")])

    def test_the_register_must_be_the_confirmed_one(self):
        rows = self.pairs[0]
        self.assertIn("register_not_confirmed", self.run_(*rows, owner=False)["blockers"])
        self.assertIn("several_candidate_registers", self.run_(*rows, candidates=[self.register, register(id="other")])["blockers"])
        nothing = self.run_(*rows, candidates=[])
        self.assertIn("register_not_found", nothing["blockers"])
        self.assertEqual({row["reason"] for row in nothing["rows"]}, {"missing_tab"})
        self.register.complete = False
        self.assertIn("incomplete_snapshot", self.run_(*rows)["blockers"])

    def test_the_report_has_counts_only(self):
        result = self.run_(self.pairs[0][0])
        report = retraction_report(result)
        self.assertEqual((report["rows"], report["outcomes"]["retract"], report["outcomes"]["pending"]), (2, 1, 1))
        for private in ("table_1-0-0", result["register"]["id"], self.imported["table_1", "table_1-0-0"]):
            self.assertNotIn(private, str(report))

    def test_a_planned_import_does_not_bring_a_retracted_row_back(self):
        key = self.pairs[0][1]
        del self.register.rows[EVIDENCE][key[1]]
        rows = {name: values[:3] if name in ("table_1", "table_2") else [] for name, values in staging().items()}
        again = plan(self.layout, rows, [self.register], self.imported, owner=confirmed(self.layout))
        self.assertEqual([row["reason"] for row in again["rows"] if row["key"] == key[1]], ["removed_from_register"])
        self.assertNotEqual(self.imported[key], digest("0"))
