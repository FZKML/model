"""The #243 rehearsal crosses the real authorization surfaces using invented inputs."""

from tempfile import TemporaryDirectory

from fzkml_common import canonical, verify
from retrieval import Access
from source_support import subject
from support import ContractTest
from trust_support import T1
from withdrawal_replay_support import HOLDERS, MARKER, OTHER, TARGET, Drill, contains, permitted, rehearse


class WithdrawalReplay(ContractTest):
    def drill(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        world = Drill(temporary.name)
        self.addCleanup(world.close)
        return world

    def test_exact_terminal_replay_and_unknown_disconnected_holder(self):
        rehearsal = rehearse()
        operation, immediate, disconnected, terminal = [verify(rehearsal[phase]) for phase in
                                                        ("operation", "immediate", "disconnected", "terminal")]
        scoped = {holder["name"]: holder for holder in operation["payload"]["holders"]}
        self.assertFalse(scoped["exported_references"]["read_after"])
        self.assertTrue(all(holder["read_after"] for name, holder in scoped.items() if name != "exported_references"))
        for phase in (immediate, disconnected, terminal):
            snapshot = {holder["name"]: holder for holder in phase["payload"]["holders"]}
            self.assertEqual(set(snapshot), HOLDERS)
            self.assertTrue(all(holder["read_before"] and not holder["read_after"] for holder in snapshot.values()))
            self.assertEqual(phase["envelope"]["decision"]["outcome"], "NO_DECISION")
        unavailable = next(holder for holder in disconnected["payload"]["holders"] if holder["name"] == "memory_replica")
        self.assertEqual((unavailable["state"], unavailable["observed_bytes"]), ("unknown", None))
        graph = rehearsal["dependency_graph"]
        self.assertTrue(HOLDERS <= graph.keys())
        self.assertEqual(graph["answer_cache"]["parents"], ["memory"])
        self.assertEqual(graph["adapter_root"]["parents"], ["source", "training_sibling"])
        self.assertEqual(graph["source"]["record"], terminal["payload"]["source"])
        self.assertNotIn(MARKER.encode(), canonical(rehearsal))
        self.assertEqual(terminal, rehearse()["terminal"])

    def test_unreconciled_holder_and_observed_leak_fail_reconciliation(self):
        world = self.drill()
        event = world.global_event(world.signed(world.target))
        reads = world.probe(world.access())
        states = dict.fromkeys(HOLDERS, "denied")
        del reads["semantic_vectors"]
        self.refused("holder_coverage_missing", world.receipt, event, reads, states, scope="source")
        reads["semantic_vectors"] = True
        self.refused("withdrawal_reconciliation_failed", world.receipt, event, reads, states, scope="source")
        reads["semantic_vectors"] = False
        states["exported_references"] = "purged"
        self.refused("purge_unconfirmed", world.receipt, event, reads, states, scope="source")

    def test_in_flight_ranking_does_not_issue_a_protected_handle(self):
        world = self.drill()
        signed = world.signed(world.target)

        def withdraw(boundary):
            if boundary == "after_ranking":
                world.global_event(signed)

        world.lexical.watch = withdraw
        pack = world.lexical.retrieve(world.old, world.query(TARGET), T1)
        self.assertFalse(contains(pack, world.target))
        self.assertNotIn(MARKER.encode(), canonical(pack))
        self.assertNotIn(MARKER.encode(), canonical(world.lexical.traces))
        world.lexical.watch = lambda _step: None
        world.assert_unrelated(world.access())
        latest_other = world.access(by="other")
        self.assertFalse(contains(world.lexical.retrieve(latest_other, world.query(TARGET), T1), world.target))
        self.assertTrue(contains(world.lexical.retrieve(latest_other, world.query(OTHER), T1), world.independent))

    def test_withdrawal_while_preparing_export_rechecks_before_rendering(self):
        world = self.drill()
        signed = world.signed(world.target)
        world.lexical.watch = lambda boundary: world.global_event(signed) if boundary == "before_export" else None
        self.assertFalse(permitted(lambda: world.lexical.export(world.old, world.pack, "publication", T1)))

    def test_grant_expiry_fences_embedding_without_tombstoning_source(self):
        world = self.drill()
        source = world.sources[TARGET]
        grant = world.grants[TARGET, "embedding"]
        expiry = "2030-01-01T00:02:00Z"
        world.lib.grant(source, "1-embedding", previous=grant, operations=["embedding"],
                        principals=["worker:reader", "worker:other"], expires_at=expiry)
        live = world.access()
        self.assertIn(world.target, live.permitted("embedding", [world.target], T1))
        later = world.access(now=expiry)
        self.assertNotIn(world.target, later.permitted("embedding", [world.target], expiry))
        self.assertIn(world.target, later.permitted("retrieval", [world.target], expiry))
        self.assertFalse(world.lib.engine.source_withdrawn(world.target))
        before_bytes = world.semantic.kept()["vector_bytes"]
        pack = world.semantic.retrieve(later, world.query(TARGET), expiry)
        self.assertTrue(contains(pack, world.target))
        self.assertLess(world.semantic.kept()["vector_bytes"], before_bytes)

    def test_interrupting_each_purge_step_is_resumable(self):

        for stage in ("delete", "lexical", "memory_replica", "adapter_lineage"):
            with self.subTest(stage=stage), TemporaryDirectory() as folder:
                world = Drill(folder)
                try:
                    command = world.signed(world.target)
                    initial = world.global_event(command)
                    holders = iter(("lexical", "memory_replica"))

                    def interrupt(step):
                        holder = next(holders) if step == "holder" else step
                        if holder == stage:
                            raise InterruptedError(stage)

                    world.lib.memory.watch = interrupt
                    if stage == "adapter_lineage":
                        world.lib.memory.purge(T1)
                        self.assertFalse(world.adapter_eligible())
                    else:
                        with self.assertRaises(InterruptedError):
                            world.lib.memory.purge(T1)
                    world.restart()
                    self.assertFalse(any(world.probe(world.access()).values()))
                    world.replica.reconnect()
                    world.retire_adapter()
                    replayed = world.lib.memory.purge(T1)
                    self.assertTrue(replayed["payload"]["complete"])
                    self.assertEqual(world.global_event(command), initial)
                    self.assertEqual(world.adapters.standing()["adapters"]["adapter:withdrawal-child"], "invalidated")
                    world.assert_unrelated(world.access())
                finally:
                    world.close()

    def test_training_withdrawal_after_planning_fences_adapters_and_keeps_retrieval(self):
        world = self.drill()
        planned = world.access()
        self.assertTrue(world.adapter_eligible(planned))
        world.lib.withdraw(world.sibling, world.sibling_grant)
        self.assertFalse(world.adapter_eligible(planned))
        self.assertFalse(world.adapter_eligible())
        self.assertFalse(world.lib.engine.source_withdrawn(subject(world.sibling)))
        self.assertTrue(contains(world.lexical.retrieve(planned, world.query(TARGET), T1), world.target))
        world.restart()
        replayed = Access(world.lib.engine, planned.principal, planned.purpose, planned.audience, planned.decisions)
        self.assertFalse(world.adapter_eligible(replayed))
        self.assertFalse(world.adapter_eligible())

    def test_repository_withdrawal_fences_both_related_training_sources(self):
        world = self.drill()
        planned = world.access()
        self.assertTrue(world.adapter_eligible(planned))
        world.global_event(world.signed(subject(world.target_repo)))
        self.assertFalse(world.adapter_eligible(planned))
        self.assertTrue(world.lib.engine.source_withdrawn(world.target))
        self.assertTrue(world.lib.engine.source_withdrawn(subject(world.sibling)))
        world.retire_adapter()
        self.assertEqual(world.adapters.standing()["adapters"]["adapter:withdrawal-child"], "invalidated")
        world.assert_unrelated(world.access())

    def test_out_of_order_event_keeps_unrelated_holder_and_borrowed_decision_is_refused(self):
        world = self.drill()
        original = world.signed(world.target)
        old_other = world.signed(world.independent)
        use = world.memory_use()
        self.assertTrue(permitted(lambda: world.replica.read(world.derived, **use)))
        self.assertFalse(permitted(lambda: world.replica.read(world.derived, **{**use, "principal": "worker:other"})))
        applied = world.global_event(original)
        self.refused("stale_policy_epoch", world.global_event, old_other)
        world.restart()
        self.assertEqual(world.global_event(original), applied)
        self.assertFalse(any(world.probe(world.access()).values()))
        world.assert_unrelated(world.access())
