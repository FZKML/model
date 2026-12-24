"""Recovery drills for optional remote evidence (#42). The cloud is a mock in memory."""

import unittest

from remote_evidence import Cloud, KeyRing, Sync
from remote_support import MASTER, WRITER, RemoteWorld, refusals
from support import NOW, ContractTest, copy, reseal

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
        self.assertEqual(self.world.sync.checkpoint(NOW)["payload"]["objects"], [])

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
        found = sync.restore(checkpoint, NOW, anchor=checkpoint["envelope"]["digest"])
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
        self.assertEqual(sync.restore(old, NOW, anchor=new["envelope"]["digest"]).report["payload"]["reason"], "stale_checkpoint")

    def test_a_stale_checkpoint(self) -> None:
        self.world.copied("one")
        old = self.world.sync.checkpoint(NOW)
        self.world.sync.checkpoint(LATER)
        for anchor in (None, old["envelope"]["digest"]):
            found = self.world.sync.restore(old, LATER, anchor=anchor)
            self.assertEqual((found.report["payload"]["reason"], found.records), ("stale_checkpoint", {}))

    def test_an_edited_checkpoint(self) -> None:
        (digest,) = self.world.copied("one")
        checkpoint = copy(self.world.sync.checkpoint(NOW))
        checkpoint["payload"]["objects"] = []
        self.assertEqual(self.world.sync.restore(checkpoint, NOW).report["payload"]["reason"], "digest_mismatch")
        self.assertEqual(self.world.sync.restore(reseal(checkpoint), NOW).report["payload"]["reason"], "stale_checkpoint")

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
        self.assertEqual(refusals(found.report), {one: "object_missing", two: "object_corrupt"})
        self.assertEqual(list(found.records), [three])

    def test_two_swapped_objects(self) -> None:
        one, two = self.world.copied("one", "two")
        checkpoint = self.world.sync.checkpoint(NOW)
        objects = self.world.cloud.bucket.objects
        left, right = self.world.name(one), self.world.name(two)
        objects[left], objects[right] = objects[right], objects[left]
        self.assertEqual(set(refusals(self.world.sync.restore(checkpoint, NOW).report).values()), {"object_corrupt"})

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
        found = sync.restore(checkpoint, NOW, anchor=checkpoint["envelope"]["digest"])
        self.assertEqual((refusals(found.report), found.records), ({digest: "key_missing"}, {}))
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
        self.assertEqual((refusals(found.report), list(found.records)), ({one: "forgotten"}, [two]))
        self.assertEqual(found.report["payload"]["status"], "COMPLETE")
        self.refused("forgotten", self.world.sync.push, one, "internal")

    def test_a_new_machine_keeps_it_forgotten(self) -> None:
        one, _ = self.world.copied("one", "two")
        self.world.sync.forget(one, "withdrawn", NOW)
        checkpoint = self.world.sync.checkpoint(NOW)
        self.assertEqual(checkpoint["payload"]["forgotten"], [one])
        sync, _, _ = self.world.new_machine()
        found = sync.restore(checkpoint, NOW, anchor=checkpoint["envelope"]["digest"])
        self.assertNotIn(one, found.records)

    def test_a_record_revoked_by_governance_does_not_return(self) -> None:
        (one,) = self.world.copied("one")
        checkpoint = self.world.sync.checkpoint(NOW)
        self.world.store.revoke(one)
        self.assertEqual(refusals(self.world.sync.restore(checkpoint, NOW).report), {one: "forgotten"})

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
        self.assertEqual(self.world.sync.expired(LATER, 30), [old])
        self.world.sync.forget(old, "expired", LATER)
        self.assertEqual(self.world.sync.expired(LATER, 30), [])
        self.assertIsNotNone(self.world.ledger.get(old))

    def test_weak_secret(self) -> None:
        self.refused("weak_key", KeyRing, MASTER[:31])


if __name__ == "__main__":
    unittest.main()
