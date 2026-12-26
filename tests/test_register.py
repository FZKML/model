"""Register reconciliation, interruption, concurrency and rollback (#4)."""

import json
from dataclasses import replace

from register_support import NAMESPACE, confirmed, pages, plan, profile, register, staging
from support import ContractTest
from trust_support import LATER, T0, T1, World

from recovery.batches import row_digest
from register import (
    Rehearsal,
    check_profile,
    compare_layout,
    confirm,
    layout_digest,
    read_register,
    reconcile_keys,
    report,
)
from trust_boundary import Principal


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
        extra, unknown, partial = register(), register(columns={}), register(complete=False)
        extra.rows["Another tab"] = {}
        short = register()
        del short.rows["Synthetic tab 28"], short.rows["Synthetic tab 03"]
        cases = [
            (profile(), [], None, "register_not_found"),
            (profile(), [register(id="other")], None, "register_not_found"),
            (profile(), [register(), register(id="other")], None, "several_candidate_registers"),
            (profile(), [register(), register()], None, "several_candidate_registers"),
            (profile(), [short], None, "missing_tab"),
            (profile(), [register()], {"table_1": 40}, "partial_batch"),
            (profile(), [extra], None, "unexpected_tab"),
            (profile(), [unknown], None, "column_mismatch"),
            (profile(), [partial], None, "incomplete_snapshot"),
            (profile(), [register(version=0)], None, "register_version_behind"),
        ]
        for layout, stores, expected, code in cases:
            result = plan(layout, staging(), stores, expected=expected)
            self.assertIn(code, result["blockers"])
            self.assertEqual(len(result["rows"]), 258)
            self.refused("plan_blocked", Rehearsal, layout, result, staging(), register())
        self.assertEqual(
            outcomes(plan(profile(), staging(), [short]))["table_3", 0], ("pending", "missing_tab")
        )


    def test_a_flag_in_the_profile_confirms_nothing(self):
        other = profile(namespace="OTHER")
        for owner in (None, confirmed(other), replace(confirmed(profile()), register_id="other")):
            result = plan(profile(), staging(), [register()], owner=owner)
            self.assertEqual(result["blockers"], ["register_not_confirmed"])

    def test_a_row_still_under_its_legacy_key(self):
        alias = {"table": "table_1", "legacy": "table_1-0-0", "canonical": "NEW-1"}
        layout, store = profile(aliases=[alias]), register()
        store.rows["Synthetic tab 01"]["table_1-0-0"] = dict(staging()["table_1"][0])
        found = outcomes(plan(layout, staging(), [store]), "table_1")
        self.assertEqual(found["table_1", 0], ("conflicting", "legacy_key_in_register"))
        self.assertEqual(reconcile_keys(layout, staging(), store)["legacy_still_in_register"], ["table_1-0-0"])
        # The same when the batch already uses the new key.
        tables = staging()
        tables["table_1"][0][layout["tables"][0]["key"]] = "NEW-1"
        result = plan(layout, tables, [store])
        self.assertEqual(outcomes(result, "table_1")["table_1", 0], ("conflicting", "legacy_key_in_register"))
        self.assertEqual(result["status"], "blocked")
        self.refused("unknown_table", check_profile, profile(aliases=[{**alias, "table": "table_99"}]))

    def test_two_legacy_keys_for_one_resource_conflict(self):
        layout = profile(aliases=[
            {"table": "table_1", "legacy": f"table_1-{n}-0", "canonical": "NEW-1"} for n in (0, 1)
        ])
        found = outcomes(plan(layout, staging(), [register()]), "table_1")
        for row in (0, 1):
            self.assertEqual(found["table_1", row], ("conflicting", "key_repeated_with_other_content"))

    def test_evidence_finds_a_resource_imported_under_its_new_key(self):
        layout = profile(
            aliases=[{"table": "table_1", "legacy": "table_1-0-0", "canonical": "NEW-1"}]
        )
        store, _ = finish({"table_1": staging()["table_1"]}, layout=layout)
        found = outcomes(plan(layout, {"table_2": staging()["table_2"]}, [store]), "table_2")
        self.assertEqual({outcome for outcome, _ in found.values()}, {"new"})

    def test_key_report(self):
        tables, store = staging(), register()
        found = reconcile_keys(profile(), tables, store)
        self.assertEqual((len(found["resource"]["only_staged"]), found["evidence_without_resource"]), (40, []))
        self.assertEqual((found["resources_without_evidence"], found["same_text_in_both_roles"]), ([], []))
        tables["table_2"][0]["evidence_field_02"] = "nowhere"
        tables["table_2"][1]["evidence_field_01"] = "table_1-1-0"
        tables["table_2"][3]["evidence_field_01"] = "table_2-2-0"
        store.rows["Synthetic tab 01"]["kept"] = {"resource_field_01": "kept"}
        found = reconcile_keys(profile(), tables, store)
        self.assertEqual(found["evidence_without_resource"], ["table_2-0-0"])
        self.assertEqual(found["same_text_in_both_roles"], ["table_1-1-0"])
        self.assertEqual(found["evidence_with_several_resources"], ["table_2-2-0"])
        self.assertEqual(found["resources_without_evidence"], ["kept", "table_1-0-0"])
        self.assertEqual(found["resource"]["only_register"], ["kept"])


class Owner(ContractTest):
    def setUp(self):
        self.world = World()
        self.addCleanup(self.world.close)
        for name, plane in (("keeper", "governance"), ("outsider", "execution")):
            person = Principal(f"{plane}:{name}", plane, frozenset({"register_owner"}), "org-r", LATER)
            self.world.authority.enroll(person, name, name.encode().ljust(32, b"-"), LATER)

    def confirm(self, by="keeper", now=T1, layout=None, role="register_owner", edit=None, **changes):
        layout = layout or profile()
        options = {key: changes.pop(key) for key in ("outcome", "policy_epoch") if key in changes}
        body = {
            "register_id": "synthetic:register", "version": 5, "layout": layout_digest(layout),
            "expires_at": "2030-01-20T00:00:00Z", **changes,
        }
        actor = {"id": self.world.authority.key_owner(by).id, "role": role}
        record = self.world.say(
            "owner", "register.confirmation", role, body, **{"actor": actor, "outcome": "PASS", **options}
        )["record"]
        self.statement = self.world.authority.sign(by, record)
        digest = record["envelope"]["digest"]
        layout["owner_confirmation"] = {"confirmed": True, "statement": digest}
        if edit:
            edit(layout)
        return confirm(self.world.authority, self.statement, layout, now)

    def test_a_confirmed_register_is_ready(self):
        layout = profile()
        owner = self.confirm(layout=layout)
        self.assertEqual(plan(layout, staging(), [register()], owner=owner)["status"], "ready")
        behind = plan(layout, staging(), [register(version=4)], owner=owner)
        self.assertEqual(behind["blockers"], ["register_version_behind"])

    def test_every_refusal(self):
        cases = {
            "owner_outside_governance": {"by": "outsider"},
            "role_not_held": {"by": "keeper", "role": "policy_owner"},
            "not_confirmed": {"outcome": "NO_DECISION"},
            "stale_policy_epoch": {"policy_epoch": 1},
            "confirmation_expired": {"now": "2030-01-20T00:00:00Z"},
            "lifetime_exceeded": {"expires_at": "2031-01-01T00:00:00Z"},
        }
        for code, options in cases.items():
            with self.subTest(code):
                expected = "actor_mismatch" if code == "role_not_held" else code
                self.refused(expected, self.confirm, **options)
        for edit in (
            lambda layout: layout["tabs"].reverse(),
            lambda layout: layout.update(register_id="other"),
            lambda layout: layout["tables"][0]["columns"].reverse(),
            lambda layout: layout["owner_confirmation"].update(statement="sha256:" + "1" * 64),
            lambda layout: layout["owner_confirmation"].update(confirmed=False),
        ):
            self.refused("confirmation_mismatch", self.confirm, edit=edit)
        self.refused("confirmation_mismatch", self.confirm, register_id="other")

    def test_withdrawing_it_stops_the_next_write(self):
        layout, tables, store = profile(), staging(), register()
        owner = self.confirm(layout=layout)
        run = Rehearsal(layout, plan(layout, tables, [store], owner=owner), tables, store)

        def check(step):
            if step == 3:
                self.world.store.revoke(self.statement["record"]["envelope"]["digest"])
            confirm(self.world.authority, self.statement, layout, T1)

        self.refused("revoked", run.run, check)
        self.assertEqual(len(run.journal), 3)
        run.rollback()
        self.assertFalse(any(store.rows.values()))

    def test_the_statement_must_be_signed(self):
        layout = profile()
        self.confirm(layout=layout)
        forged = {**self.statement, "auth": {"key_id": "keeper", "mac": "0" * 64}}
        self.refused("unauthenticated", confirm, self.world.authority, forged, layout, T1)
        self.assertLess(T0, T1)


class Snapshot(ContractTest):
    ROWS = [tuple(f"{row}-{column}" for column in range(4)) for row in range(20)]

    def read(self, found, **options):
        return read_register("synthetic:register", profile(), found, **options)

    def test_pages_in_any_order_and_twice(self):
        found = pages(table_3=self.ROWS)
        self.assertEqual(len(found), 30)
        whole = self.read(found)
        self.assertEqual(self.read([*reversed(found), found[3]]), whole)
        self.assertEqual((whole.version, len(whole.rows["Synthetic tab 03"]), len(whole.rows)), (5, 20, 28))
        self.assertTrue(compare_layout(profile(), whole)["same"])
        self.assertEqual(plan(profile(), staging(), [whole])["status"], "ready")

    def test_a_missing_page_is_refused_wherever_it_is(self):
        found = pages(table_3=self.ROWS)
        for page in found:
            if page.tab == "Synthetic tab 03":
                rest = [other for other in found if other is not page]
                self.refused("incomplete_snapshot", self.read, rest)
        self.refused("incomplete_snapshot", self.read, [])
        overlap = replace(found[3], start=found[3].start - 1)
        self.refused("incomplete_snapshot", self.read, [*found[:3], overlap, *found[4:]])

    def test_an_edit_while_reading_is_refused(self):
        found = pages(table_3=self.ROWS)
        for change in ({"version": 6}, {"total": 21}, {"header": ("a", "b", "c", "d")}):
            changed = [*found[:3], replace(found[3], **change), *found[4:]]
            self.refused("snapshot_changed", self.read, changed)

    def test_ambiguous_rows_are_refused(self):
        again = [*self.ROWS, self.ROWS[0]]
        self.refused("key_repeated_in_register", self.read, pages(table_3=again))
        for key in ("", " x"):
            self.refused("bad_key_in_register", self.read, pages(table_3=[(key, "b", "c", "d")]))
        self.refused("ambiguous_columns", self.read, pages(table_3=[("a", "b")]))
        self.refused("wrong_type_in_register", self.read, pages(table_3=[(5, "b", "c", "d")]))
        blank = self.read(pages(table_3=[("", "", "", ""), *self.ROWS]))
        self.assertEqual(len(blank.rows["Synthetic tab 03"]), 20)

    def test_layout_differences_are_named(self):
        store = register()
        store.rows["synthetic TAB-28"] = store.rows.pop("Synthetic tab 28")
        header = store.columns["Synthetic tab 03"]
        store.columns["Synthetic tab 03"] = [*header[1:], "new column"]
        store.columns["Synthetic tab 04"] = list(reversed(header))
        found = compare_layout(profile(), store)
        self.assertEqual(found["similar_tabs"], [["Synthetic tab 28", "synthetic TAB-28"]])
        self.assertEqual((found["tables"][2]["missing"], found["tables"][2]["unexpected"]), ([header[0]], ["new column"]))
        self.assertEqual((found["tables"][3]["reordered"], found["tables"][3]["same"]), (True, False))
        result = plan(profile(), staging(), [store])
        self.assertEqual(result["blockers"], ["column_mismatch", "missing_tab", "unexpected_tab"])

    def test_a_missing_key_column_is_a_layout_difference(self):
        found = [
            replace(page, header=("x", *page.header[1:])) if page.tab == "Synthetic tab 03" else page
            for page in pages(table_3=self.ROWS)
        ]
        store = self.read(found)
        self.assertEqual(plan(profile(), staging(), [store])["blockers"], ["column_mismatch"])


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

    def test_the_same_batch_from_two_people(self):
        other = Rehearsal(profile(), plan(profile(), self.tables, [self.store]), self.tables, self.store)
        self.attempt().run()
        rows, version = json.dumps(self.store.rows, sort_keys=True), self.store.version
        self.refused("concurrent_edit", other.run)
        self.assertEqual((json.dumps(self.store.rows, sort_keys=True), self.store.version), (rows, version))
        self.assertEqual(other.journal, [])

    def test_two_imports_at_once_stop_at_the_first_difference(self):
        other = self.attempt([])

        def meanwhile(step):
            if step == 5:
                self.refused("concurrent_edit", other.run)

        self.attempt().run(meanwhile)
        self.assertEqual((other.journal, self.store.version), ([], 5 + 258))

    def test_planning_again_after_a_lost_journal_finishes_the_import(self):
        with self.assertRaises(Interrupted):
            self.attempt().run(stop_at(100))
        # The journal is gone. A new plan sees what arrived and adds only the rest.
        self.result = plan(profile(), self.tables, [self.store])
        self.assertEqual(report(self.result)["outcomes"]["duplicate"], 100)
        self.attempt().run()
        expected, _ = finish()
        self.assertEqual((self.store.rows, self.store.version), (expected.rows, expected.version))
        self.assertEqual(set(self.store.owners.values()), {NAMESPACE})
