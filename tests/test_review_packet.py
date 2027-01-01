"""Review packet preparation uses exact synthetic evidence and grants no authority."""

from fzkml_common import canonical, seal, verify
from reviewer.domains import DOMAINS, SPECIALTIES
from reviewer_support import HEAD, IDS, NEXT, REVIEW, ReviewWorld
from support import ContractTest, digest
from trust_support import T0, T1


def receipt(commit=HEAD, clean=True):
    return seal(
        kind="common.receipt", subject_id=f"synthetic:receipt:{commit}",
        payload={
            "schema_version": "1.0.0", "source_commit": commit, "source_tree": "d" * 40, "source_clean": clean,
            "environment": {"python": "3.13", "sqlite": "synthetic", "jsonschema": "synthetic", "platform": "linux"},
            "checks": [{"command": "synthetic command text", "expected_exit": 0, "observed_exit": 1,
                        "tests_run": 2, "tests_skipped": 1, "output_digest": digest("b")}],
            "not_run": ["synthetic unavailable test"], "limitations": ["synthetic observations only"],
            "independent_acceptance": "NOT_OBTAINED",
        },
        purpose="evidence", actor={"id": "tool:registry_test", "role": "producer"}, policy_epoch=0, created_at=T0,
        outcome="NO_DECISION", reasons=["producer_only"], invalidated_by=["source_commit_changed"],
    )


class Packet(ContractTest):
    def setUp(self):
        self.world = ReviewWorld()
        self.addCleanup(self.world.close)
        self.register = self.world.register

    def request(self, *items, **changes):
        digests = [item["envelope"]["digest"] for item in items]
        return self.register.request(self.world.request(evidence=digests, **changes), T0)

    def test_exact_scope_test_results_and_unresolved_items(self):
        log = receipt()
        source = log["envelope"]["digest"]
        missing = digest("e")
        request = self.register.request(self.world.request(evidence=[missing, source]), T0)
        options = {"evidence": [log], "tests": {"offline": source, "rerun": None}, "assumptions": ["provider_unknown"]}
        record = verify(self.register.packet(REVIEW, T1, **options))
        payload = record["payload"]
        self.assertEqual(payload["base_commit"], request["payload"]["base_commit"])
        self.assertEqual(payload["head_commit"], HEAD)
        self.assertEqual(payload["diff_digest"], request["payload"]["diff_digest"])
        self.assertEqual(payload["request"], request["envelope"]["digest"])
        self.assertEqual(payload["paths"], request["payload"]["paths"])
        self.assertEqual(payload["required_domains"], ["governance"])
        self.assertEqual(payload["missing_evidence"], [missing])
        self.assertEqual(payload["assumptions"], ["provider_unknown"])
        self.assertEqual([row["status"] for row in payload["tests"]], ["RECORDED", "MISSING"])
        self.assertEqual(payload["tests"][0]["checks"][0]["observed_exit"], 1)
        self.assertEqual(payload["tests"][0]["checks"][0]["tests_skipped"], 1)
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(payload["authority"], "NONE")
        self.assertEqual(payload["independent_acceptance"], "NOT_OBTAINED")
        self.assertNotIn(b"synthetic command text", canonical(record))
        self.assertNotIn(IDS["agent"].encode(), canonical(record))
        self.assertEqual(canonical(self.register.packet(REVIEW, T1, **options)), canonical(record))
        self.assertEqual(self.world.store.records.count("reviewer.packet"), 0)
        self.assertEqual(self.world.store.records.count("reviewer.appointment"), 0)

    def test_stale_and_dirty_test_observations_do_not_supply_results(self):
        stale, dirty = receipt(NEXT), receipt(clean=False)
        self.request(stale, dirty)
        tests = {name: item["envelope"]["digest"] for name, item in (("stale", stale), ("dirty", dirty))}
        record = self.register.packet(REVIEW, T1, evidence=[stale, dirty], tests=tests)
        self.assertEqual([(row["status"], row["checks"]) for row in record["payload"]["tests"]],
                         [("DIRTY_TREE", []), ("REVISION_MISMATCH", [])])

    def test_unlisted_material_is_refused_and_the_current_request_is_used(self):
        log = receipt()
        first = self.request(log)
        self.refused("evidence_not_requested", self.register.packet, REVIEW, T1, evidence=[receipt(NEXT)])
        self.refused("evidence_not_requested", self.register.packet, REVIEW, T1, tests={"other": digest("e")})
        current = self.request(log, head_commit=NEXT)
        old = first["envelope"]["digest"]
        self.assertNotEqual(current["envelope"]["digest"], old)
        packet = self.register.packet(REVIEW, T1, evidence=[log])
        self.assertEqual(packet["payload"]["request"], current["envelope"]["digest"])
        self.assertEqual(packet["payload"]["head_commit"], NEXT)
        self.world.store.revoke(IDS["coordinator"])
        self.refused("revoked", self.register.packet, REVIEW, T1)

    def test_specialties_use_registered_domains(self):
        self.assertEqual(set(SPECIALTIES), {
            "programming", "cryptography", "zk_proofs", "machine_learning", "aggregation",
            "privacy", "rust", "native_systems", "supply_chain_security",
        })
        self.assertTrue(all(domains and domains <= DOMAINS for domains in SPECIALTIES.values()))
        self.request(receipt(), paths=["benchmarks/conformance/example.py"], domains=["cryptography", "arithmetic"])
        packet = self.register.packet(REVIEW, T1)
        self.assertEqual(packet["payload"]["specialties"], ["cryptography", "zk_proofs"])

    def test_a_packet_refuses_superseded_evidence(self):
        source = receipt()
        self.request(source)
        self.register.supersede(self.world.notice(source["envelope"]["digest"]), T1)
        self.refused("evidence_superseded", self.register.packet, REVIEW, T1, evidence=[source])
