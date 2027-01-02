"""A durable source tombstone and an operation-specific grant have different scopes."""

from contextlib import contextmanager
from unittest.mock import patch

from fzkml_common import ContractError, canonical
from rights_support import READER, RightsWorld
from source_support import git, repository, subject
from support import ContractTest
from trust_support import T1

OPS = ("storage", "retrieval", "embedding", "rag", "training", "fine_tuning", "redistribution")


class DurableRights(ContractTest):
    def setUp(self):
        self.world = RightsWorld()
        self.addCleanup(self.world.close)
        self.engine = self.world.engine

    def decision(self, *sources, operation="retrieval", **changes):
        return self.engine.decide(self.world.ask(*sources, operation=operation, **changes), T1)

    def test_stale_signed_permit_cannot_be_admitted_after_epoch_change(self):
        source = self.world.source()
        old = self.world.grant_statement(source)
        store = self.world.store
        store.advance_epoch(self.world.ledger, "synthetic_epoch")
        self.refused("stale_policy_epoch", self.engine.record_grant, old, T1)
        self.assertEqual(self.decision(source)["payload"]["reason"], "rights_unknown")
        self.world.grant(source)
        self.assertTrue(self.decision(source)["payload"]["allowed"])

    def test_revocation_before_the_admission_lock_refuses_both_statement_kinds(self):
        source = self.world.source()
        store = self.world.store
        for key, statement, admit, ledger, kind in (
            ("rights", self.world.grant_statement(source), self.engine.record_grant, store.records, "rights.grant"),
            ("reader", self.world.ask(source), self.engine.decide, self.world.ledger, "rights.decision"),
        ):
            original = store.transaction

            @contextmanager
            def at_boundary():
                # The key withdrawal won the lock before the pending statement did.
                store.revoke(f"key:{key}")
                with original():
                    yield

            with self.subTest(kind=kind), patch.object(store, "transaction", at_boundary):
                self.refused("revoked", admit, statement, T1)
            self.assertEqual(ledger.count(kind), 0)

    def test_scoped_rights_recheck_training_export_and_audience(self):
        source = self.world.source(b"invented protected marker")
        self.world.grant(source, operations=["retrieval"])
        decision = self.decision(source)
        for operation in ("storage", "embedding", "rag", "training", "fine_tuning", "redistribution"):
            self.assertFalse(self.decision(source, operation=operation)["payload"]["allowed"])
            self.assertEqual(self.engine.refusals([(decision, subject(source))], principal=READER, operation=operation,
                                                   now=T1), ["operation_mismatch"])
        use = {"principal": READER, "operation": "retrieval", "now": T1}
        key = subject(source)
        for field, value, code in (("declared_purpose", "different_use", "purpose_mismatch"),
                                   ("audience", "public", "audience_not_covered"),
                                   ("audience", "unknown_audience", "audience_not_covered")):
            self.assertEqual(self.engine.refusals([(decision, key)], **use, **{field: value}), [code])
            with self.assertRaisesRegex(ContractError, code), self.engine.using(decision, identity=key, **use, **{field: value}):
                self.fail("scope change allowed")
        with self.engine.using(decision, identity=key, **use, audience="named_principals"):
            pass
        self.assertNotIn(b"invented protected marker", canonical(decision))

    def test_global_withdrawal_denies_cached_and_new_decisions_for_every_operation(self):
        fully_granted = self.world.source()
        self.world.grant(fully_granted, operations=list(OPS))
        decisions = {operation: self.decision(fully_granted, operation=operation) for operation in OPS}
        self.assertTrue(all(decision["payload"]["allowed"] for decision in decisions.values()))
        self.world.store.revoke(subject(fully_granted))
        # The product epoch did not advance yet. The tombstone itself must fence reads.
        self.assertEqual(self.world.store.epoch, self.world.ledger.epoch)
        self.world.grant(fully_granted, "after-withdrawal", operations=list(OPS))
        for operation, decision in decisions.items():
            self.assertEqual(self.engine.refusals([(decision, subject(fully_granted))], principal=READER,
                                                  operation=operation, now=T1), ["rights_withdrawn"])
            self.assertEqual(self.decision(fully_granted, operation=operation)["payload"]["reason"], "rights_withdrawn")

    def test_ancestor_and_mixed_source_withdrawal_preserve_unrelated_source(self):
        parent = self.world.add(repository())
        child = self.world.add(git("blob", b"invented child", parent))
        independent = self.world.source(b"invented independent")
        self.world.grant(child, "child")
        self.world.grant(independent, "unrelated")
        held = self.decision(child, independent)
        unrelated = self.decision(independent)
        self.assertTrue(held["payload"]["allowed"])
        self.world.store.revoke(subject(parent))
        self.assertTrue(self.engine.source_withdrawn(subject(child)))
        self.assertFalse(self.engine.source_withdrawn(subject(independent)))
        self.assertEqual(self.engine.refusals([(held, subject(child)), (held, subject(independent)),
                                               (unrelated, subject(independent))], principal=READER, operation="retrieval",
                                              now=T1), ["rights_withdrawn", "rights_withdrawn", None])

    def test_operation_revocation_does_not_remove_other_grants(self):
        source = self.world.source()
        withdrawn = self.world.grant(source, "train", operations=["training"])
        self.world.grant(source, "retrieval")
        held = self.decision(source)
        self.world.withdraw(source, withdrawn)
        self.assertFalse(self.engine.source_withdrawn(subject(source)))
        self.assertEqual(self.decision(source, operation="training")["payload"]["reason"], "rights_withdrawn")
        self.assertEqual(self.engine.refusals([(held, subject(source))], principal=READER, operation="retrieval", now=T1), [None])

    def test_revoked_source_record_digest_fences_children_and_existing_hints(self):
        parent = self.world.add(repository(number="42"))
        child = self.world.add(git("blob", b"invented input", parent))
        independent = self.world.source(b"another input")
        for name, source in (("child", child), ("other", independent)):
            self.world.grant(source, name)
        earlier = self.decision(child)
        other = self.decision(independent)
        with self.engine.using(earlier, principal=READER, operation="retrieval", identity=subject(child), now=T1):
            pass
        self.world.store.revoke(parent["envelope"]["digest"])
        self.assertTrue(self.engine.source_withdrawn(subject(child)))
        self.assertEqual(self.decision(child)["payload"]["reason"], "rights_withdrawn")
        self.assertEqual(self.engine.refusals([(earlier, subject(child)), (other, subject(independent))],
                                              principal=READER, operation="retrieval", now=T1), ["rights_withdrawn", None])
