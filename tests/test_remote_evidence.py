"""Recovery drills for optional remote evidence (#42). The cloud is a mock in memory."""

import sqlite3
import unittest
from typing import Any
from unittest import mock

import remote_evidence.sync
from fzkml_common import reference
from remote_evidence import Checkpoint, Cloud, KeyRing, Sync
from remote_support import MASTER, WRITER, RemoteWorld
from support import NOW, ContractTest, copy, digest, note, reseal
from trust_boundary import GovernanceStore

LATER = "2030-03-01T00:00:00Z"


class RemoteTest(ContractTest):
    def setUp(self) -> None:
        self.world = RemoteWorld()
        self.addCleanup(self.world.close)


class LocalTest(ContractTest):
    def test_everything_local_works_without_a_cloud(self) -> None:
        world = RemoteWorld(cloud=False)
        self.addCleanup(world.close)
        digest = world.add()
        self.assertEqual((world.sync.push(digest, "internal"), world.sync.deliver()), ("disabled", 0))
        self.assertIsNotNone(world.ledger.get(digest))
        self.assertEqual(world.sync.forget(digest, "revoked", NOW)["payload"]["remote"], "NEVER_SENT")
        found = world.sync.restore(world.sync.checkpoint(NOW), NOW)
        self.assertEqual((found.report["payload"]["reason"], found.records), ("disabled", {}))

    def test_a_real_cloud_is_refused(self) -> None:
        world = RemoteWorld(cloud=False)
        self.addCleanup(world.close)
        self.refused("network_disabled", Sync, world.store, world.ledger, world.keys, Cloud(WRITER, "network"))


class SendTest(RemoteTest):
    def test_duplicate_delivery_stores_once(self) -> None:
        digest = self.world.add()
        for _ in range(3):
            self.world.sync.push(digest, "internal")
        self.assertEqual(self.world.sync.deliver(), 3)
        self.assertEqual((len(self.world.cloud.bucket.objects), len(self.world.cloud.index.rows)), (1, 1))

    def test_the_remote_side_sees_no_content_and_no_digest(self) -> None:
        (digest,) = self.world.copied("PRIVATE-MARKER")
        seen = repr((self.world.cloud.bucket.objects, self.world.cloud.index.rows))
        self.assertNotIn("PRIVATE-MARKER", seen)
        self.assertNotIn(digest.removeprefix("sha256:"), seen)

    def test_a_crash_between_object_and_index_is_repaired_by_the_next_delivery(self) -> None:
        (digest,) = self.world.copied("one")
        self.world.cloud.index.rows.clear()
        self.world.sync.push(digest, "internal")
        self.world.sync.deliver()
        self.assertEqual(list(self.world.cloud.index.rows), [self.world.name(digest)])

    def test_a_foreign_object_is_never_replaced(self) -> None:
        digest = self.world.add()
        name = self.world.name(digest)
        self.world.cloud.bucket.objects[name] = b"foreign"
        self.world.sync.push(digest, "internal")
        for _ in range(9):
            self.world.sync.deliver()
        self.assertEqual((self.world.cloud.queue.dead, self.world.cloud.queue.waiting), ([name], []))
        self.assertEqual(self.world.cloud.bucket.objects[name], b"foreign")
        self.assertEqual(self.world.sync.checkpoint(NOW).parts, ())

    def test_one_bad_message_does_not_lose_its_batch(self) -> None:
        digests = [self.world.add(text) for text in ("one", "two", "three")]
        for digest in digests:
            self.world.sync.push(digest, "internal")
        real = self.world.ledger.get
        answers = iter([sqlite3.OperationalError("busy")])

        def flaky(digest: str) -> object:
            for error in answers:
                raise error
            return real(digest)

        with mock.patch.object(self.world.ledger, "get", flaky):
            self.assertEqual((self.world.sync.deliver(), self.world.sync.deliver()), (2, 1))

    def test_the_ingest_boundary(self) -> None:
        ingest = self.world.cloud.ingest
        good = ingest.sign(WRITER, "a" * 64, b"data")
        self.refused("unauthenticated", ingest.put, "b" * 64, b"data", good)
        self.refused("unauthenticated", ingest.put, "a" * 64, b"date", good)
        self.refused("object_too_large", ingest.put, "a" * 64, b"", good)
        self.assertEqual(self.world.cloud.bucket.objects, {})

    def test_what_may_be_sent(self) -> None:
        digest = self.world.add()
        for name in ("confidential", "restricted", "unknown"):
            self.refused("data_class_exceeded", self.world.sync.push, digest, name)
        self.refused("unknown_record", self.world.sync.push, "sha256:" + "0" * 64, "public")


class RestoreTest(RemoteTest):
    def test_a_new_machine_gets_everything_back(self) -> None:
        digests = self.world.copied("one", "two")
        checkpoint = self.world.sync.checkpoint(NOW)
        sync, _, ledger = self.world.new_machine()
        found = sync.restore(checkpoint, NOW, anchor=checkpoint.anchor)
        self.assertEqual(found.report["payload"]["status"], "COMPLETE")
        self.assertEqual(found.records, {digest: self.world.ledger.get(digest) for digest in digests})
        for digest in digests:
            self.assertIsNone(ledger.get(digest))

    def test_a_new_machine_needs_the_anchor(self) -> None:
        self.world.copied("one")
        old = self.world.sync.checkpoint(NOW)
        new = self.world.sync.checkpoint(LATER)
        sync, _, _ = self.world.new_machine()
        self.assertEqual(sync.restore(new, NOW).report["payload"]["reason"], "anchor_missing")
        self.assertEqual(sync.restore(old, NOW, anchor=new.anchor).report["payload"]["reason"], "stale_checkpoint")

    def test_a_stale_checkpoint(self) -> None:
        self.world.copied("one")
        old = self.world.sync.checkpoint(NOW)
        self.world.sync.checkpoint(LATER)
        for anchor in (None, old.anchor):
            found = self.world.sync.restore(old, LATER, anchor=anchor)
            self.assertEqual((found.report["payload"]["reason"], found.records), ("stale_checkpoint", {}))

    def test_an_edited_checkpoint(self) -> None:
        (digest,) = self.world.copied("one")
        saved = self.world.sync.checkpoint(NOW)

        def reason(changed: Checkpoint) -> str:
            found = self.world.sync.restore(changed, NOW)
            self.assertEqual(found.records, {})
            return str(found.report["payload"]["reason"])

        edited = copy(saved.record)
        edited["payload"]["parts"] = []
        self.assertEqual(reason(Checkpoint(edited, ())), "digest_mismatch")
        self.assertEqual(reason(Checkpoint(reseal(edited), ())), "stale_checkpoint")
        part = copy(saved.parts[0])
        part["payload"]["forgotten"] = [digest]
        self.assertEqual(reason(Checkpoint(saved.record, ())), "part_missing")
        self.assertEqual(reason(Checkpoint(saved.record, (part,))), "digest_mismatch")
        self.assertEqual(reason(Checkpoint(saved.record, (reseal(part),))), "part_missing")

    def test_lost_and_corrupt_objects_are_named_and_the_rest_returns(self) -> None:
        one, two, three = self.world.copied("one", "two", "three")
        checkpoint = self.world.sync.checkpoint(NOW)
        objects = self.world.cloud.bucket.objects
        del objects[self.world.name(one)]
        changed = bytearray(objects[self.world.name(two)])
        changed[-1] ^= 1
        objects[self.world.name(two)] = bytes(changed)
        found = self.world.sync.restore(checkpoint, NOW)
        self.assertEqual(found.report["payload"]["status"], "PARTIAL")
        self.assertEqual(dict(found.refused), {one: "object_missing", two: "object_corrupt"})
        self.assertEqual(list(found.records), [three])

    def test_a_new_machine_does_not_accept_old_policy(self) -> None:
        (digest,) = self.world.copied("one")
        self.world.store.advance_epoch(self.world.ledger, "rotation")
        checkpoint = self.world.sync.checkpoint(NOW)
        # Policy moves on once more, and nobody saves another checkpoint.
        self.world.store.advance_epoch(self.world.ledger, "rotation")
        sync, store, ledger = self.world.new_machine()
        record = sync.restore(checkpoint, NOW, anchor=checkpoint.anchor).records[digest]
        self.assertEqual((store.epoch, ledger.epoch), (2, 2))
        self.refused("stale_policy_epoch", ledger.append, record)

    def test_more_records_than_one_part_holds(self) -> None:
        with mock.patch.object(remote_evidence.sync, "PART_ITEMS", 2):
            digests = self.world.copied(*(str(number) for number in range(5)))
            for digest in digests[:3]:
                self.world.sync.forget(digest, "withdrawn", NOW)
            more = self.world.copied("a", "b", "c")
            checkpoint = self.world.sync.checkpoint(NOW)
        self.assertEqual(len(checkpoint.parts), 3)
        sync, _, _ = self.world.new_machine()
        found = sync.restore(checkpoint, NOW, anchor=checkpoint.anchor)
        self.assertEqual(set(found.records), {*digests[3:], *more})
        self.assertTrue(all(sync.forgotten(digest) for digest in digests[:3]))

    def test_only_the_named_checkpoint_is_restored(self) -> None:
        (digest,) = self.world.copied("one")
        saved = self.world.sync.checkpoint(NOW)
        for changed, anchor in (
            (Checkpoint(saved.parts[0], saved.parts), None), (saved, digest),
        ):
            found = self.world.sync.restore(changed, NOW, anchor=anchor)
            self.assertEqual((found.report["payload"]["status"], found.records), ("REFUSED", {}))
        self.assertEqual(self.world.sync.restore(Checkpoint(saved.parts[0], ()), NOW).report["payload"]["reason"], "wrong_record_kind")

    def test_a_sealed_object_opens_only_unchanged_and_under_its_name(self) -> None:
        keys, one, two = self.world.keys, self.world.name(digest("1")), self.world.name(digest("2"))
        sealed = keys.seal(one, b"synthetic")
        self.assertEqual(keys.open(one, sealed), b"synthetic")
        for name, data in ((two, sealed), (one, sealed[:-1] + b"!"), (one, sealed[:-1]), (one, b"")):
            self.refused("object_corrupt", keys.open, name, data)

    def test_two_swapped_objects(self) -> None:
        one, two = self.world.copied("one", "two")
        checkpoint = self.world.sync.checkpoint(NOW)
        objects = self.world.cloud.bucket.objects
        left, right = self.world.name(one), self.world.name(two)
        objects[left], objects[right] = objects[right], objects[left]
        self.assertEqual(set(dict(self.world.sync.restore(checkpoint, NOW).refused).values()), {"object_corrupt"})

    def test_a_partial_index_is_rebuilt(self) -> None:
        self.world.copied("one", "two")
        checkpoint = self.world.sync.checkpoint(NOW)
        before = dict(self.world.cloud.index.rows)
        self.world.cloud.index.rows.popitem()
        found = self.world.sync.restore(checkpoint, NOW)
        self.assertEqual((found.report["payload"]["status"], found.report["payload"]["index_repaired"]), ("COMPLETE", 1))
        self.assertEqual(self.world.cloud.index.rows, before)

    def test_without_the_key_nothing_returns(self) -> None:
        (digest,) = self.world.copied("one")
        checkpoint = self.world.sync.checkpoint(NOW)
        sync, _, _ = self.world.new_machine(KeyRing(b"another-secret".ljust(32, b"-")))
        found = sync.restore(checkpoint, NOW, anchor=checkpoint.anchor)
        self.assertEqual((dict(found.refused), found.records), ({digest: "key_missing"}, {}))
        self.assertEqual(found.report["payload"]["status"], "PARTIAL")

    def test_a_stopped_system_restores_nothing(self) -> None:
        self.world.copied("one")
        checkpoint = self.world.sync.checkpoint(NOW)
        self.world.store.stop("incident:1")
        self.assertEqual(self.world.sync.restore(checkpoint, NOW).report["payload"]["reason"], "stopped")

    def test_restored_records_from_an_old_epoch_give_nothing(self) -> None:
        (digest,) = self.world.copied("one")
        checkpoint = self.world.sync.checkpoint(NOW)
        self.world.store.advance_epoch(self.world.ledger, "rotation")
        record = self.world.sync.restore(checkpoint, NOW).records[digest]
        self.refused("stale_policy_epoch", self.world.ledger.require_current, record)


class DrillTest(RemoteTest):
    """What goes wrong during a real recovery."""

    def refusal(self, sync: Sync, saved: Checkpoint, anchor: str | None = None) -> str:
        found = sync.restore(saved, NOW, anchor=anchor)
        self.assertEqual((found.report["payload"]["status"], found.records), ("REFUSED", {}))
        return str(found.report["payload"]["reason"])

    def test_every_kind_of_damage_is_named_and_nothing_else_is_lost(self) -> None:
        one, two = self.world.copied("one", "two")
        saved = self.world.sync.checkpoint(NOW)
        good = dict(self.world.cloud.bucket.objects)
        name = self.world.name(one)
        for damaged in (b"", good[name][:-1], good[name] + b"!", bytes(len(good[name])), good[self.world.name(two)]):
            with self.subTest(size=len(damaged)):
                self.world.cloud.bucket.objects = {**good, name: damaged}
                sync, _, _ = self.world.new_machine()
                found = sync.restore(saved, NOW, anchor=saved.anchor)
                self.assertEqual((dict(found.refused), list(found.records)), ({one: "object_corrupt"}, [two]))
                self.assertEqual(found.report["payload"]["status"], "PARTIAL")

    def test_restoring_twice_changes_nothing(self) -> None:
        one, two = self.world.copied("one", "two")
        self.world.sync.forget(one, "withdrawn", NOW)
        saved = self.world.sync.checkpoint(NOW)
        sync, store, ledger = self.world.new_machine()
        first = sync.restore(saved, NOW, anchor=saved.anchor)
        state = (store.epoch, ledger.epoch, store.records.count("sync.tombstone"))
        again = sync.restore(saved, LATER, anchor=saved.anchor)
        self.assertEqual((again.records, again.refused), (first.records, first.refused))
        self.assertEqual(list(first.records), [two])
        self.assertEqual((store.epoch, ledger.epoch, store.records.count("sync.tombstone")), state)
        self.assertEqual(state, (1, 1, 1))

    def test_a_new_machine_does_not_go_back_to_an_older_checkpoint(self) -> None:
        self.world.copied("one")
        old = self.world.sync.checkpoint(NOW)
        new = self.world.sync.checkpoint(LATER)
        sync, _, _ = self.world.new_machine()
        self.assertEqual(sync.restore(new, NOW, anchor=new.anchor).report["payload"]["status"], "COMPLETE")
        # Someone finds an older copy, together with its own anchor.
        self.assertEqual(self.refusal(sync, old, old.anchor), "stale_checkpoint")
        self.assertEqual(sync.restore(new, NOW, anchor=new.anchor).report["payload"]["status"], "COMPLETE")

    def test_a_later_checkpoint_follows_an_earlier_one(self) -> None:
        self.world.copied("one")
        old = self.world.sync.checkpoint(NOW)
        new = self.world.sync.checkpoint(LATER)
        sync, _, _ = self.world.new_machine()
        for saved in (old, new):
            self.assertEqual(sync.restore(saved, NOW, anchor=saved.anchor).report["payload"]["status"], "COMPLETE")

    def test_an_old_copy_of_the_governance_store_is_noticed(self) -> None:
        (one,) = self.world.copied("one")
        old = self.world.sync.checkpoint(NOW)
        behind = GovernanceStore()
        self.addCleanup(behind.close)
        self.world.store.db.backup(behind.db)
        self.world.sync.forget(one, "withdrawn", NOW)
        new = self.world.sync.checkpoint(LATER)
        sync = Sync(behind, self.world.ledger, KeyRing(MASTER), self.world.cloud)
        # With the anchor, neither the old nor the new checkpoint is accepted by the old store.
        self.assertEqual(self.refusal(sync, old, new.anchor), "stale_checkpoint")
        self.assertEqual(self.refusal(sync, new, new.anchor), "stale_checkpoint")
        # The way out is an empty store, which takes over what was forgotten.
        fresh, _, _ = self.world.new_machine()
        self.assertEqual(fresh.restore(new, NOW, anchor=new.anchor).records, {})
        self.assertTrue(fresh.forgotten(one))

    def test_one_missing_key_loses_one_record(self) -> None:
        one, two = self.world.copied("one", "two")
        saved = self.world.sync.checkpoint(NOW)
        keys = KeyRing(MASTER)
        keys.destroy(keys.name(one))
        sync, _, _ = self.world.new_machine(keys)
        found = sync.restore(saved, NOW, anchor=saved.anchor)
        self.assertEqual((dict(found.refused), list(found.records)), ({one: "key_missing"}, [two]))
        self.assertEqual(found.report["payload"]["status"], "PARTIAL")

    def test_a_restart_does_not_bring_destroyed_keys_back(self) -> None:
        one, two = self.world.copied("one", "two")
        sealed = dict(self.world.cloud.bucket.objects)
        self.world.sync.forget(one, "revoked", NOW)
        keys = KeyRing(MASTER)
        Sync(self.world.store, self.world.ledger, keys, self.world.cloud)
        self.refused("key_missing", keys.open, self.world.name(one), sealed[self.world.name(one)])
        self.assertTrue(keys.open(self.world.name(two), sealed[self.world.name(two)]))


class PropagationTest(RemoteTest):
    """What was made from something withdrawn goes with it."""

    def test_revoking_a_source_reaches_everything_made_from_it(self) -> None:
        chain = self.world.chain("one", "two", "three", source="source:synthetic")
        (other,) = self.world.copied("other")
        saved = self.world.sync.checkpoint(NOW)
        self.assertEqual(len(self.world.sync.restore(saved, NOW).records), 4)
        self.world.store.revoke("source:synthetic")
        found = self.world.sync.restore(saved, NOW)
        self.assertEqual((dict(found.refused), list(found.records)), (dict.fromkeys(chain, "forgotten"), [other]))
        self.assertEqual(self.world.sync.due(NOW, 30), dict.fromkeys(chain, "withdrawn"))
        for digest in chain:
            self.refused("forgotten", self.world.sync.push, digest, "internal")
            self.assertEqual(self.world.sync.forget(digest, "withdrawn", NOW)["payload"]["remote"], "DELETED")
        self.assertEqual(self.world.sync.due(NOW, 30), {})
        self.assertEqual(list(self.world.cloud.bucket.objects), [self.world.name(other)])

    def test_only_what_comes_after_goes(self) -> None:
        for how in ("revoke", "forget"):
            with self.subTest(how):
                self.setUp()
                one, two, three = self.world.chain("one", "two", "three")
                if how == "revoke":
                    self.world.store.revoke(two)
                else:
                    self.world.sync.forget(two, "withdrawn", NOW)
                saved = self.world.sync.checkpoint(NOW)
                self.assertEqual(saved.parts[0]["payload"]["forgotten"], sorted([two, three]))
                self.assertEqual(list(self.world.sync.restore(saved, NOW).records), [one])

    def test_a_new_machine_does_not_know_the_source_and_still_refuses(self) -> None:
        chain = self.world.chain("one", "two", source="source:synthetic")
        before = dict(self.world.cloud.bucket.objects)
        self.world.store.revoke("source:synthetic")
        saved = self.world.sync.checkpoint(NOW)
        self.world.cloud.bucket.objects.update(before)
        sync, _, _ = self.world.new_machine()
        found = sync.restore(saved, NOW, anchor=saved.anchor)
        self.assertEqual(found.records, {})
        self.assertEqual(sync.due(NOW, 30), dict.fromkeys(chain, "withdrawn"))

    def test_a_new_machine_follows_the_inputs_of_what_it_fetched(self) -> None:
        self.world.chain("one", "two", source="source:synthetic")
        saved = self.world.sync.checkpoint(NOW)
        sync, store, _ = self.world.new_machine()
        # Revoked after the last checkpoint, and entered again by hand on the new machine.
        store.revoke("source:synthetic")
        found = sync.restore(saved, NOW, anchor=saved.anchor)
        self.assertEqual((found.records, found.report["payload"]["refused"]["forgotten"]), ({}, 2))

    def test_a_revocation_while_waiting_sends_nothing(self) -> None:
        one = self.world.add("one")
        record = self.world.ledger.get(one)
        assert record is not None
        two = self.world.add("two", inputs=[reference("note", record)])
        self.world.sync.push(two, "internal")
        self.world.store.revoke(one)
        self.assertEqual((self.world.sync.deliver(), self.world.cloud.bucket.objects), (0, {}))

    def test_the_end_of_retention_takes_nothing_else_along(self) -> None:
        one, two = self.world.chain("one", "two")
        self.world.sync.forget(one, "expired", NOW)
        saved = self.world.sync.checkpoint(NOW)
        self.assertEqual(list(self.world.sync.restore(saved, NOW).records), [two])
        sync, _, _ = self.world.new_machine()
        self.assertEqual(list(sync.restore(saved, NOW, anchor=saved.anchor).records), [two])

    def test_a_withdrawal_after_the_end_of_retention_still_counts(self) -> None:
        one, two = self.world.chain("one", "two")
        self.world.sync.forget(one, "expired", NOW)
        self.assertEqual(self.world.sync.forget(one, "withdrawn", NOW)["payload"]["reason"], "withdrawn")
        self.assertEqual(self.world.sync.forget(one, "expired", NOW)["payload"]["reason"], "withdrawn")
        self.assertEqual(self.world.sync.due(NOW, 30), {two: "withdrawn"})
        saved = self.world.sync.checkpoint(NOW)
        self.assertEqual(self.world.sync.restore(saved, NOW).records, {})

    def test_a_withdrawal_survives_a_new_machine(self) -> None:
        (one,) = self.world.chain("one")
        two = self.world.add("two", inputs=[reference("note", self.world.ledger.get(one))])
        self.world.sync.forget(one, "withdrawn", NOW)
        saved = self.world.sync.checkpoint(NOW)
        for _ in range(2):  # Also through a second restore.
            sync, _, ledger = self.world.new_machine()
            sync.restore(saved, NOW, anchor=saved.anchor)
            record = note(
                "later", subject_id="synthetic:note:later", policy_epoch=ledger.epoch,
                inputs=[reference("note", self.world.ledger.get(one))],
            )
            ledger.append(record)
            self.refused("forgotten", sync.push, record["envelope"]["digest"], "internal")
            saved = sync.checkpoint(NOW)
        self.assertTrue(self.world.sync.withdrawn(two))

    def test_a_withdrawal_reaches_past_a_missing_record(self) -> None:
        for gap in ("lost", "expired", "never_sent"):
            with self.subTest(gap):
                self.setUp()
                one, two, three = self.world.chain("one", "two", "three", source="source:synthetic")
                if gap == "expired":
                    self.world.sync.forget(two, "expired", NOW)
                saved = self.world.sync.checkpoint(NOW)
                if gap == "lost":
                    del self.world.cloud.bucket.objects[self.world.name(two)]
                if gap == "never_sent":
                    saved = self._without(two)
                sync, _, _ = self.world.new_machine()
                self.assertIn(three, sync.restore(saved, NOW, anchor=saved.anchor).records)
                saved = sync.checkpoint(NOW)  # The lineage passes through a machine without the records.
                for revoked in ("source:synthetic", one):
                    sync, store, _ = self.world.new_machine()
                    store.revoke(revoked)
                    found = sync.restore(saved, NOW, anchor=saved.anchor)
                    self.assertEqual((dict(found.records), found.refused[three]), ({}, "forgotten"))

    def _without(self, digest: str) -> Any:
        self.world.store.db.execute("DELETE FROM sync_objects WHERE record = ?", (digest,))
        return self.world.sync.checkpoint(NOW)

    def test_an_older_part_counts_everything_forgotten_as_withdrawn(self) -> None:
        one, _ = self.world.chain("one", "two")
        self.world.sync.forget(one, "expired", NOW)
        saved = self.world.sync.checkpoint(NOW)
        part = copy(saved.parts[0])
        for key in ("withdrawn", "lineage"):
            del part["payload"][key]
        part["payload"]["schema_version"] = "1.0.0"
        part = reseal(part)
        record = copy(saved.record)
        record["payload"]["parts"] = [part["envelope"]["digest"]]
        record = reseal(record)
        sync, _, _ = self.world.new_machine()
        found = sync.restore(Checkpoint(record, (part,)), NOW, anchor=record["envelope"]["digest"])
        self.assertEqual((found.report["payload"]["status"], dict(found.records)), ("COMPLETE", {}))


class ForgetTest(RemoteTest):
    def test_forgotten_is_forgotten_everywhere(self) -> None:
        one, two = self.world.copied("one", "two")
        old_object = dict(self.world.cloud.bucket.objects)
        before = self.world.sync.checkpoint(NOW)
        self.assertEqual(self.world.sync.forget(one, "revoked", NOW)["payload"]["remote"], "DELETED")
        self.assertNotIn(self.world.name(one), self.world.cloud.bucket.objects)
        # The provider brings the object back, for example from its own backup.
        self.world.cloud.bucket.objects.update(old_object)
        found = self.world.sync.restore(before, NOW)
        self.assertEqual((dict(found.refused), list(found.records)), ({one: "forgotten"}, [two]))
        self.assertEqual(found.report["payload"]["status"], "COMPLETE")
        self.refused("forgotten", self.world.sync.push, one, "internal")

    def test_a_new_machine_keeps_it_forgotten(self) -> None:
        one, two = self.world.copied("one", "two")
        self.world.sync.forget(one, "withdrawn", NOW)
        checkpoint = self.world.sync.checkpoint(NOW)
        self.world.store.revoke(two)
        self.world.store.revoke("agent:synthetic")
        checkpoint = self.world.sync.checkpoint(NOW)
        self.assertEqual(checkpoint.parts[0]["payload"]["forgotten"], sorted([one, two]))
        sync, store, _ = self.world.new_machine()
        self.assertEqual(sync.restore(checkpoint, NOW, anchor=checkpoint.anchor).records, {})
        # An old copy of the ledger turns up, and someone sends the records again.
        late = Sync(store, self.world.ledger, self.world.keys, self.world.cloud)
        for digest in (one, two):
            self.refused("forgotten", late.push, digest, "internal")
        following = sync.checkpoint(LATER)
        self.assertEqual(following.parts[0]["payload"]["forgotten"], sorted([one, two]))

    def test_a_revoked_record_is_not_sent(self) -> None:
        one, two = self.world.add("one"), self.world.add("two")
        self.world.sync.push(one, "internal")
        for digest in (one, two):
            self.world.store.revoke(digest)
        self.refused("forgotten", self.world.sync.push, two, "internal")
        self.assertEqual((self.world.sync.deliver(), self.world.cloud.bucket.objects), (0, {}))

    def test_a_new_machine_can_finish_and_start_deletions(self) -> None:
        one, two, three = self.world.copied("one", "two", "three")
        for digest in (one, two):
            self.world.cloud.bucket.locked.add(self.world.name(digest))
        self.world.sync.forget(one, "withdrawn", NOW)
        self.world.store.revoke(two)
        checkpoint = self.world.sync.checkpoint(NOW)
        sync, _, _ = self.world.new_machine()
        sync.restore(checkpoint, NOW, anchor=checkpoint.anchor)
        self.assertEqual(sync.due(NOW, 30), {one: "withdrawn", two: "withdrawn"})
        self.assertEqual(sync.due(LATER, 30), {one: "withdrawn", two: "withdrawn", three: "expired"})
        self.world.cloud.bucket.locked.clear()
        for digest, reason in sync.due(LATER, 30).items():
            self.assertEqual(sync.forget(digest, reason, LATER)["payload"]["remote"], "DELETED")
        self.assertEqual((sync.due(LATER, 30), self.world.cloud.bucket.objects), ({}, {}))

    def test_a_record_revoked_by_governance_does_not_return(self) -> None:
        (one,) = self.world.copied("one")
        checkpoint = self.world.sync.checkpoint(NOW)
        self.world.store.revoke(one)
        self.assertEqual(dict(self.world.sync.restore(checkpoint, NOW).refused), {one: "forgotten"})

    def test_a_locked_object_is_unreadable_at_once_and_deleted_later(self) -> None:
        (one,) = self.world.copied("one")
        name = self.world.name(one)
        self.world.cloud.bucket.locked.add(name)
        self.assertEqual(self.world.sync.forget(one, "revoked", NOW)["payload"]["remote"], "PENDING")
        self.refused("key_missing", self.world.keys.open, name, self.world.cloud.bucket.objects[name])
        self.world.cloud.bucket.locked.clear()
        self.assertEqual(self.world.sync.forget(one, "revoked", LATER)["payload"]["remote"], "DELETED")
        self.assertEqual(self.world.cloud.bucket.objects, {})

    def test_forgetting_while_waiting_sends_nothing(self) -> None:
        digest = self.world.add()
        self.world.sync.push(digest, "internal")
        self.world.sync.forget(digest, "revoked", NOW)
        self.assertEqual((self.world.sync.deliver(), self.world.cloud.bucket.objects), (0, {}))

    def test_retention(self) -> None:
        old = self.world.add("old", created="2030-01-01T00:00:00Z")
        new = self.world.add("new", created="2030-02-20T00:00:00Z")
        for digest in (old, new):
            self.world.sync.push(digest, "internal")
        self.world.sync.deliver()
        self.assertEqual(self.world.sync.due(LATER, 30), {old: "expired"})
        self.world.sync.forget(old, "expired", LATER)
        self.assertEqual(self.world.sync.due(LATER, 30), {})
        self.assertIsNotNone(self.world.ledger.get(old))

    def test_weak_secret(self) -> None:
        self.refused("weak_key", KeyRing, MASTER[:31])


if __name__ == "__main__":
    unittest.main()
