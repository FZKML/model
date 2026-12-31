"""Live scope checks around the existing permission engine (#165)."""

from itertools import chain
from unittest.mock import patch

from retrieval import Access
from retrieval_support import MAIN, OPEN, Desk, paths
from source_support import subject
from support import ContractTest
from trust_support import T1


class ScopedBatches(ContractTest):
    def setUp(self):
        self.desk = Desk()
        self.addCleanup(self.desk.world.close)
        self.desk.allow(OPEN)
        self.access = self.desk.access()
        self.identity = subject(self.desk.sources[OPEN, "src/lib.rs"])

    def test_only_available_hints_reach_the_live_engine(self):
        engine = self.access.engine
        with patch.object(engine, "refusals", wraps=engine.refusals) as batch:
            asked = chain((f"synthetic:{i}" for i in range(10_000)), (self.identity, self.identity))
            self.assertEqual(list(self.access.permitted("retrieval", asked, T1)), [self.identity])
            self.assertEqual(batch.call_count, 1)
            self.assertEqual(len(batch.call_args.args[0]), 1)

    def test_changed_audience_or_purpose_cannot_reuse_narrower_hints(self):
        self.assertIn(self.identity, self.access.permitted("retrieval", [self.identity], T1))
        self.access.audience = "public"
        self.assertEqual(self.access.permitted("retrieval", [self.identity], T1), {})
        self.access.audience = "organization"
        self.access.purpose = "different_purpose"
        self.assertEqual(self.access.permitted("retrieval", [self.identity], T1), {})
        denied = self.desk.ask(self.access, "Where is checked_sum defined?", revisions=MAIN)
        self.assertEqual(paths(denied), [])

    def test_single_use_decision_iterator_still_supplies_provenance(self):
        access = Access(self.access.engine, self.access.principal, self.access.purpose,
                        self.access.audience, iter(self.access.decisions))
        pack = self.desk.ask(access, "Where is checked_sum defined?")
        self.assertIn("src/lib.rs", paths(pack))
        self.assertTrue(any(link["role"] == "rights_decision" for link in pack["envelope"]["inputs"]))
