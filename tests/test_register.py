"""Register reconciliation, interruption, concurrency and rollback (#4)."""

import json

from register_support import profile, register, staging
from support import ContractTest

from recovery.batches import row_digest
from register import Rehearsal, check_profile, plan, report


def outcomes(result, table=None):
    return {
        (r["table"], r["position"]): (r["outcome"], r["reason"])
        for r in result["rows"]
        if table in (None, r["table"])
    }


def finish(tables=None, store=None, imported=None, layout=None):
    layout, tables, store = layout or profile(), tables or staging(), store or register()
    result = plan(layout, tables, [store], imported)
    return store, Rehearsal(layout, result, tables, store).run()


class Interrupted(Exception):
    pass


def stop_at(count):
    def hook(step):
        if step == count:
            raise Interrupted

    return hook


class Profile(ContractTest):
    def test_counts_are_fixed(self):
        check_profile(profile())
        for role, code in ((0, "wrong_column_count"), (1, "wrong_column_count")):
            bad = profile()
            bad["tables"][role]["columns"].append("extra")
            self.refused(code, check_profile, bad)
        self.refused("schema_violation", check_profile, profile(tabs=profile()["tabs"][:27]))
        self.refused("schema_violation", check_profile, profile(tables=profile()["tables"][:8]))

    def test_routes_are_unambiguous(self):
        bad = profile()
        bad["tables"][3]["tab"] = bad["tables"][4]["tab"]
        self.refused("ambiguous_route", check_profile, bad)
        bad = profile()
        bad["tables"][3]["tab"] = "Elsewhere"
        self.refused("unknown_tab", check_profile, bad)
        bad = profile()
        bad["tables"][5]["role"] = "resource"
        bad["tables"][5]["columns"] = [f"c{n}" for n in range(19)]
        self.refused("ambiguous_route", check_profile, bad)
        chain = [{"table": "table_1", "legacy": a, "canonical": b} for a, b in ("xy", "yz")]
        self.refused("ambiguous_alias", check_profile, profile(aliases=chain))


class Plan(ContractTest):
    def test_all_258_rows_are_accounted_for_without_the_restricted_table(self):
        tables = staging() | {"evaluator_only_answers": [{"never": "read"}]}
        result = plan(profile(), tables, [register()])
        summary = report(result)
        self.assertEqual(
            (summary["rows"], summary["outcomes"]["new"], summary["status"]), (258, 258, "ready")
        )
        self.assertEqual((summary["tables"], summary["excluded_tables"]), (9, 1))

    def test_replay_adds_nothing(self):
        store, imported = finish()
        for ledger in (imported, None):  # also when the import ledger was lost
            again = report(plan(profile(), staging(), [store], ledger))
            self.assertEqual(again["outcomes"]["duplicate"], 258)
        self.assertEqual(again["status"], "ready")

    def test_updates_and_edits_are_told_apart(self):
        store, imported = finish()
        tables = staging()
        tables["table_3"][0]["other_field_02"] = "revised"
        tables["table_3"][1]["other_field_02"] = "revised"
        tab = store.rows["Synthetic tab 03"]
        tab["table_3-1-0"]["other_field_03"] = "edited by a person"
        del tab["table_3-2-0"]
        result = plan(profile(), tables, [store], imported)
        found = outcomes(result, "table_3")
        self.assertEqual(found["table_3", 0], ("updated", "changed_since_last_import"))
        self.assertEqual(found["table_3", 1], ("conflicting", "register_was_edited"))
        self.assertEqual(found["table_3", 2], ("conflicting", "removed_from_register"))
        self.assertEqual(result["blockers"], ["conflicts_present"])

    def test_bad_rows_are_rejected_with_a_reason(self):
        tables = staging()
        tables["table_4"][0].pop("other_field_04")
        tables["table_4"][1]["other_field_01"] = ""
        tables["table_4"][2]["other_field_02"] = 3
        found = outcomes(plan(profile(), tables, [register()]), "table_4")
        self.assertEqual(
            [found["table_4", n][1] for n in range(3)], ["wrong_columns", "bad_key", "wrong_type"]
        )
        result = plan(profile(), {"table_99": [{"a": "b"}]}, [register()])
        self.assertEqual(result["blockers"], ["unknown_table"])

    def test_repeated_keys(self):
        tables = staging()
        tables["table_5"].append(dict(tables["table_5"][0]))
        clash = dict(tables["table_5"][1], other_field_02="other")
        tables["table_5"].append(clash)
        found = outcomes(plan(profile(), tables, [register()]), "table_5")
        self.assertEqual(found["table_5", 40], ("duplicate", "repeated_in_batch"))
        for position in (1, 41):  # neither copy wins by order
            self.assertEqual(found["table_5", position][0], "conflicting")

    def test_key_of_another_project_conflicts_even_with_equal_content(self):
        tables, store = staging(), register()
        store.rows["Synthetic tab 01"]["table_1-0-0"] = dict(tables["table_1"][0])
        store.owners["Synthetic tab 01", "table_1-0-0"] = "ANOTHER-PROJECT"
        found = outcomes(plan(profile(), tables, [store]), "table_1")
        self.assertEqual(found["table_1", 0], ("conflicting", "key_owned_by_another_namespace"))

    def test_legacy_alias_keeps_the_original_key(self):
        layout = profile(
            aliases=[{"table": "table_1", "legacy": "table_1-0-0", "canonical": "NEW-1"}]
        )
        row = plan(layout, staging(), [register()])["rows"][0]
        self.assertEqual((row["key"], row["original_key"]), ("NEW-1", "table_1-0-0"))
        store, _ = finish(layout=layout)
        self.assertEqual(
            store.rows["Synthetic tab 01"]["NEW-1"]["resource_field_01"], "table_1-0-0"
        )

    def test_evidence_waits_for_its_source(self):
        tables = staging()
        tables["table_2"][0]["evidence_field_02"] = "nowhere"
        tables["table_1"][1].pop("resource_field_19")  # source row rejected
        found = outcomes(plan(profile(), tables, [register()]), "table_2")
        self.assertEqual(found["table_2", 0], ("pending", "missing_source"))
        self.assertEqual(found["table_2", 1], ("pending", "missing_source"))
        self.assertEqual(found["table_2", 2][0], "new")

    def test_every_blocker(self):
        unconfirmed = profile(owner_confirmation={"confirmed": False, "statement": None})
        short = register()
        del short.rows["Synthetic tab 28"], short.rows["Synthetic tab 03"]
        cases = [
            (unconfirmed, [register()], None, "register_not_confirmed"),
            (profile(), [], None, "register_not_found"),
            (profile(), [register(id="other")], None, "register_not_found"),
            (profile(), [register(), register(id="other")], None, "several_candidate_registers"),
            (profile(), [register(), register()], None, "several_candidate_registers"),
            (profile(), [short], None, "missing_tab"),
            (profile(), [register()], {"table_1": 40}, "partial_batch"),
        ]
        for layout, stores, expected, code in cases:
            result = plan(layout, staging(), stores, expected=expected)
            self.assertIn(code, result["blockers"])
            self.assertEqual(len(result["rows"]), 258)
            self.refused("plan_blocked", Rehearsal, layout, result, staging(), register())
        self.assertEqual(
            outcomes(plan(profile(), staging(), [short]))["table_3", 0], ("pending", "missing_tab")
        )


class Import(ContractTest):
    def setUp(self):
        self.tables, self.store = staging(), register()
        self.result = plan(profile(), self.tables, [self.store])

    def attempt(self, journal=None):
        return Rehearsal(profile(), self.result, self.tables, self.store, journal)

    def test_resume_after_a_stop_at_any_kind_of_point(self):
        expected, _ = finish()
        for point in (0, 1, 100, 257, -1, -100, -258):  # negative: after intent, before write
            self.setUp()
            run = self.attempt()
            with self.assertRaises(Interrupted):
                run.run(stop_at(point))
            journal = json.loads(json.dumps(run.journal))  # restart
            self.attempt(journal).run()
            self.assertEqual(
                (self.store.rows, self.store.version), (expected.rows, expected.version), point
            )

    def test_change_between_plan_and_import_stops_it(self):
        self.store.version += 1
        self.refused("concurrent_edit", self.attempt().run)
        self.assertFalse(any(self.store.rows.values()))

    def test_change_during_import_stops_it(self):
        run = self.attempt()

        def edit(step):
            if step == 10:
                self.store.rows["Synthetic tab 28"]["x"] = {"by": "a person"}
                self.store.version += 1

        self.refused("concurrent_edit", run.run, edit)
        self.assertEqual(len(run.journal), 10)

    def test_edit_behind_a_lost_write_is_noticed_without_a_version_change(self):
        run = self.attempt()
        with self.assertRaises(Interrupted):
            run.run(stop_at(-258))  # the last row, so no later write would notice
        lost = run.journal[-1]
        self.store.rows[lost["tab"]][lost["key"]] = {"by": "a person"}
        self.refused("concurrent_edit", self.attempt(run.journal).run)

    def test_changed_batch_is_noticed(self):
        self.tables["table_1"][0]["resource_field_02"] = "swapped"
        self.refused("batch_changed", self.attempt().run)

    def test_rollback_restores_the_exact_state(self):
        finish(self.tables, self.store)
        imported = {("table_3", "table_3-0-0"): row_digest(self.tables["table_3"][0])}
        before = json.dumps(self.store.rows, sort_keys=True), self.store.version
        self.tables["table_3"][0]["other_field_02"] = "revised"
        self.tables["table_3"].append({f"other_field_0{n}": f"extra{n}" for n in range(1, 5)})
        self.result = plan(profile(), self.tables, [self.store], imported)
        for point in (None, 1, -2):
            run = self.attempt()
            try:
                run.run(stop_at(point))
            except Interrupted:
                pass
            run.rollback()
            self.assertEqual(
                (json.dumps(self.store.rows, sort_keys=True), self.store.version), before
            )

    def test_rollback_refuses_to_overwrite_a_later_edit(self):
        run = self.attempt()
        run.run()
        self.store.rows["Synthetic tab 01"]["table_1-0-0"]["resource_field_02"] = "later"
        self.store.version += 1
        self.refused("concurrent_edit", run.rollback)
        self.assertEqual(len(run.journal), 258)
