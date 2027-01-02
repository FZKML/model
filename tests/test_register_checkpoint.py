"""Synthetic checkpoint integrity, recovery, and future read boundary (#4)."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fzkml_common import canonical, load, seal, sha256
from recovery import History, read_batch, withdraw
from recovery.batches import row_digest
from register import BoundPage, ReadLimits, Rehearsal, layout_digest, read_confirmed_register, retraction, retraction_report
from register_support import NAMESPACE, confirmed, pages, plan, profile, register, staging
from support import ACTOR, NOW, ContractTest
from test_register import Interrupted, stop_at
from trust_boundary import Principal
from trust_support import LATER, T1, World


class Checkpoints(ContractTest):
    def setUp(self):
        self.profile, self.tables, self.store = profile(), staging(), register()
        self.result = plan(self.profile, self.tables, [self.store])

    def run_for(self):
        return Rehearsal(self.profile, self.result, self.tables, self.store)

    def resume(self, checkpoint, **changes):
        return Rehearsal.resume(**{"profile": self.profile, "result": self.result, "tables": self.tables,
                                  "register": self.store, "checkpoint": checkpoint, "policy_epoch": 0, **changes})

    def test_exact_checkpoint_recovers_after_intent_then_second_import_is_noop(self):
        run = self.run_for()
        with self.assertRaises(Interrupted):
            run.run(stop_at(-129))
        self.assertEqual(run.progress(), {"planned": 258, "applied": 128, "pending_intents": 1, "unstarted": 129})
        checkpoint = load(canonical(run.checkpoint(actor=ACTOR, at=NOW, policy_epoch=0)))
        expected = self.resume(checkpoint)
        self.assertEqual(expected.run(), expected.run())
        final = (json.dumps(self.store.rows, sort_keys=True), self.store.version, dict(self.store.owners))
        follow = Rehearsal(self.profile, plan(self.profile, self.tables, [self.store]), self.tables, self.store)
        self.assertEqual(len(follow.run()), 258)
        self.assertEqual(final, (json.dumps(self.store.rows, sort_keys=True), self.store.version, dict(self.store.owners)))
        self.assertEqual(expected.progress(), {"planned": 258, "applied": 258, "pending_intents": 0, "unstarted": 0})

    def test_disk_checkpoint_keeps_previous_write_when_replacement_is_interrupted(self):
        run = self.run_for()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "checkpoint.json"

            def save(at=NOW):
                run.save_checkpoint(path, actor=ACTOR, at=at, policy_epoch=0)

            def interrupt_after_intent(step):
                if step == -2:
                    save()
                    raise Interrupted()

            with self.assertRaises(Interrupted):
                run.run(interrupt_after_intent)
            old = path.read_bytes()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch("register.rehearsal.os.replace", side_effect=OSError("synthetic interruption")):
                self.refused("checkpoint_write_failed", save, T1)
            self.assertEqual(path.read_bytes(), old)
            self.assertEqual(list(path.parent.iterdir()), [path])
            resumed = self.resume(load(old))
            self.assertEqual(resumed.progress()["pending_intents"], 1)
            self.assertEqual(len(resumed.run()), 258)
            self.assertEqual(self.store.version, 263)

    def test_checkpoint_rejects_stale_policy_changed_batch_and_changed_plan(self):
        run = self.run_for()
        with self.assertRaises(Interrupted):
            run.run(stop_at(2))
        checkpoint = run.checkpoint(actor=ACTOR, at=NOW, policy_epoch=0)
        self.refused("stale_policy_epoch", self.resume, checkpoint, policy_epoch=1)
        self.refused("checkpoint_mismatch", self.resume, checkpoint, result={**self.result, "excluded_tables": 1})
        self.tables["table_1"][-1]["resource_field_02"] = "changed synthetic row"
        self.refused("batch_changed", self.resume, checkpoint)
        self.assertEqual(self.store.version, 7)

    def test_checkpoint_boundary_refuses_a_real_profile(self):
        checkpoint = self.run_for().checkpoint(actor=ACTOR, at=NOW, policy_epoch=0)
        self.profile["synthetic"] = False
        self.refused("synthetic_profile_required", self.run_for().checkpoint, actor=ACTOR, at=NOW, policy_epoch=0)
        self.refused("synthetic_profile_required", self.resume, checkpoint)

    def test_validly_sealed_checkpoint_cannot_reorder_intents(self):
        run = self.run_for()
        with self.assertRaises(Interrupted):
            run.run(stop_at(2))
        old = run.checkpoint(actor=ACTOR, at=NOW, policy_epoch=0)
        changed = {**old["payload"], "intents": old["payload"]["intents"][::-1]}
        wrong = seal(kind="register.checkpoint", subject_id="register:checkpoint:" + sha256(canonical(changed))[7:],
                     payload=changed, actor=ACTOR, purpose="synthetic_test", policy_epoch=0, created_at=NOW)
        self.refused("journal_mismatch", self.resume, wrong)
        self.assertEqual(self.store.version, 7)

    def test_retraction_uses_only_locally_unsupported_history_rows(self):
        imported = self.run_for().run()
        original = {name: (next(iter(rows[0])), rows[:1]) for name, rows in self.tables.items()}
        local = read_batch(NAMESPACE, original)
        foreign = read_batch("synthetic-foreign", original)
        history = History()
        first, second = sha256(b"one synthetic copy"), sha256(b"another synthetic copy")
        history.absorb(local, package=first)
        history.absorb(local, package=second)
        history.absorb(foreign, package=first)
        before = (self.store.version, dict(self.store.owners))

        def report():
            return retraction_report(retraction(self.profile, history, [self.store], imported, confirmed(self.profile)))

        withdraw(history, first, "source_withdrawn")
        self.assertEqual(report()["rows"], 0)
        withdraw(history, second, "source_withdrawn")
        self.assertEqual(report()["outcomes"]["retract"], 9)
        self.assertEqual(report()["status"], "ready")
        self.assertEqual(before, (self.store.version, self.store.owners))

    def test_edit_after_intent_does_not_get_overwritten(self):
        run = self.run_for()

        def edit(step):
            if step == -1:
                self.store.rows["Synthetic tab 01"]["table_1-0-0"] = {"synthetic": "an edit after the intent"}
                self.store.version += 1

        self.refused("concurrent_edit", run.run, edit)
        self.assertEqual(self.store.rows["Synthetic tab 01"]["table_1-0-0"], {"synthetic": "an edit after the intent"})
        self.assertEqual(len(run.journal), 1)

    def test_rollback_restores_absence_of_owner_metadata(self):
        previous = dict(self.tables["table_1"][0])
        key = previous["resource_field_01"]
        self.store.rows["Synthetic tab 01"][key] = previous
        self.tables["table_1"][0]["resource_field_02"] = "new synthetic value"
        result = plan(self.profile, self.tables, [self.store], {("table_1", key): row_digest(previous)})
        run = Rehearsal(self.profile, result, self.tables, self.store)
        with self.assertRaises(Interrupted):
            run.run(stop_at(1))
        self.assertEqual(self.store.owners["Synthetic tab 01", key], NAMESPACE)
        run.rollback()
        self.assertNotIn(("Synthetic tab 01", key), self.store.owners)
        self.assertEqual(self.store.rows["Synthetic tab 01"][key], previous)
        self.assertEqual(self.store.version, 5)


class Connector(ContractTest):
    def setUp(self):
        self.world = World()
        self.addCleanup(self.world.close)
        self.world.authority.enroll(Principal("governance:keeper", "governance", frozenset({"register_owner"}), "org-r", LATER),
                                    "keeper", b"invented-register-key".ljust(32, b"-"), LATER)
        self.profile = profile()
        body = {"register_id": self.profile["register_id"], "version": 5, "layout": layout_digest(self.profile),
                "expires_at": "2030-01-20T00:00:00Z"}
        record = self.world.say("owner", "register.confirmation", "register_owner", body,
                                actor={"id": "governance:keeper", "role": "register_owner"}, outcome="PASS")["record"]
        self.statement = self.world.authority.sign("keeper", record)
        self.profile["owner_confirmation"] = {"confirmed": True, "statement": record["envelope"]["digest"]}
        self.requests = []

    def read(self, provider, authorize=lambda *_: True, **more):
        return read_confirmed_register(self.profile, self.world.authority, self.statement, provider,
                                       authorize=authorize, clock=lambda: T1, **more)

    def provider(self, extra=lambda page: page, change=lambda: None):
        class Provider:
            def pages(_, register_id, version, tabs):
                self.requests.append((register_id, version, tabs))
                for page in pages():
                    yield extra(BoundPage(register_id, page))
                    change()
        return Provider()

    def test_confirmed_revision_and_complete_layout(self):
        for snapshot in (self.read(self.provider()), self.read(self.provider())):
            self.assertTrue(snapshot.complete)
            self.assertEqual(snapshot.version, 5)
            self.assertEqual(len(snapshot.rows), 28)
        self.assertEqual(self.requests, [("synthetic:register", 5, tuple(self.profile["tabs"]))] * 2)

    def test_missing_rights_wrong_register_or_changed_revision_stops_the_reader(self):
        self.refused("register_read_denied", self.read, self.provider(), authorize=lambda *_: False)
        self.assertEqual(self.requests, [])
        self.refused("snapshot_changed", self.read, self.provider(lambda page: replace(page, register_id="synthetic:other")))
        self.refused("snapshot_changed", self.read,
                     self.provider(lambda page: replace(page, page=replace(page.page, version=6))))

    def test_revocation_during_pagination_discards_the_snapshot(self):
        def revoke():
            self.world.store.revoke(self.statement["record"]["envelope"]["digest"])

        self.refused("revoked", self.read, self.provider(change=revoke))

    def test_bad_pages_and_each_read_budget_abort_without_a_partial_snapshot(self):
        for limits in (ReadLimits(pages=1), ReadLimits(cells=1), ReadLimits(utf8_bytes=1)):
            with self.subTest(limits=limits):
                self.refused("snapshot_limit", self.read, self.provider(), limits=limits)
        larger = self.provider(lambda bound: replace(
            bound, page=replace(bound.page, total=2, rows=(("cell",), ("other",))),
        ))
        self.refused("snapshot_limit", self.read, larger, limits=ReadLimits(rows=1))
        self.refused("invalid_read_limits", self.read, self.provider(), limits=ReadLimits(pages=True))
        for changes in ({"start": True}, {"total": -1}, {"rows": [["unsealed cell"]]}):
            with self.subTest(changes=changes):
                self.refused("invalid_snapshot_page", self.read,
                             self.provider(lambda bound: replace(bound, page=replace(bound.page, **changes))))

    def test_duplicate_provider_pages_consume_read_budget(self):
        class Endless:
            def pages(_, register_id, version, tabs):
                page = next(iter(pages()))
                while True:
                    yield BoundPage(register_id, page)

        self.refused("snapshot_limit", self.read, Endless(), limits=ReadLimits(pages=3))
