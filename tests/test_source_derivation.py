"""Synthetic observations and live provenance receipts (#8)."""

from fzkml_common import canonical, load, seal, sha256
from source_identity import Registry, record_derivation, verify_derivation
from source_support import OBSERVER, T0, artifact, identity, subject
from support import ContractTest
from trust_boundary import GovernanceStore


OUT = b"synthetic derived bytes"


class DerivedProvenance(ContractTest):
    def setUp(self):
        self.store = GovernanceStore()
        self.addCleanup(self.store.close)
        self.registry = Registry(self.store.records, self.store)
        self.original = artifact(b"same evidence", name="input")
        self.other_owner = artifact(b"same evidence", name="input", owner="org:other")
        self.output = artifact(OUT, name="output")
        self.first = self.observe(self.original, "first")
        self.copy = self.observe(self.original, "second")
        self.other = self.observe(self.other_owner, "second")
        self.produced = self.observe(self.output, "output")

    def observe(self, record, place):
        return self.registry.observe(record, origin=f"https://example.invalid/synthetic/{place}", audience="organization")

    def derive(self, material, **changes):
        return record_derivation(self.registry, **{
            "output": subject(self.produced), "material": material, "transform_code": sha256(b"transform"),
            "transform_config": sha256(b"options"), "content": OUT, "actor": OBSERVER, "at": T0, **changes,
        })

    def test_exact_occurrences_and_owners_stay_distinct(self):
        names = [subject(self.first), subject(self.other)]
        record = self.derive(names)
        self.assertEqual(self.derive(reversed(names)), record)
        self.assertEqual(verify_derivation(self.registry, record, now=T0), record)
        self.assertNotEqual(self.derive([subject(self.copy), subject(self.other)]), record)
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertNotIn(b"same evidence", canonical(record))
        self.assertNotIn(b"example.invalid", canonical(record))
        self.assertEqual(len(self.registry.duplicates(sha256(b"same evidence"))), 2)

    def test_rejects_unknown_observation_wrong_content_and_self_derivation(self):
        self.refused("unknown_occurrence", self.derive, ["synthetic:absent"])
        self.refused("artifact_mismatch", self.derive, [subject(self.first)], content=b"changed")
        self.refused("self_derivation", self.derive, [subject(self.produced)])
        self.refused("invalid_materials", self.derive, [subject(self.first)] * 2)

    def test_conflict_and_revoked_occurrence_invalidate_a_prior_receipt(self):
        record = self.derive([subject(self.first)])
        self.store.revoke(subject(self.first))
        self.refused("source_withdrawn", verify_derivation, self.registry, record, now=T0)
        clean = self.derive([subject(self.copy)])
        self.observe(artifact(b"new bytes same revision", name="input"), "conflicting")
        self.refused("source_conflict", verify_derivation, self.registry, clean, now=T0)

    def test_archive_member_cannot_claim_another_owners_container(self):
        container = subject(self.output)
        wrong = identity("archive_member", {"container": container, "path": "note.txt"}, sha256(OUT), b"row", "org:other")
        self.refused("owner_mismatch", self.observe, wrong, "member")
        proper = identity("archive_member", {"container": container, "path": "note.txt"}, sha256(OUT), b"row")
        observed = self.observe(proper, "member")
        result = self.derive([subject(observed)], output=subject(self.other), content=b"same evidence")
        self.store.revoke(container)
        self.refused("source_withdrawn", verify_derivation, self.registry, result, now=T0)

    def test_scientific_research_domains_pin_receipts_without_implying_validation(self):
        materials = [subject(self.first)]
        original = self.derive(materials)
        self.assertEqual(original["payload"]["schema_version"], "1.0.0")
        domains = ("cryptography", "zero_knowledge", "federated_learning", "distributed_protocols", "native_systems")
        receipts = [self.derive(materials, research_domain=domain) for domain in domains]
        for domain, receipt in zip(domains, receipts):
            with self.subTest(domain=domain):
                decoded = load(canonical(receipt))
                self.assertEqual(verify_derivation(self.registry, decoded, now=T0), receipt)
                self.assertEqual(receipt["payload"]["research_domain"], domain)
                self.assertEqual(receipt["payload"]["schema_version"], "1.1.0")
                self.assertEqual(receipt["envelope"]["inputs"], original["envelope"]["inputs"])
                self.assertEqual(receipt["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(len({subject(record) for record in [original, *receipts]}), 6)
        self.refused("schema_violation", self.derive, materials, research_domain="invented domain")
        self.assertEqual(self.derive(materials), original)
        self.store.revoke(subject(self.first))
        for receipt in [original, *receipts]:
            self.refused("source_withdrawn", verify_derivation, self.registry, receipt, now=T0)

    def test_receipt_requires_the_registered_occurrence_to_pin_its_parent(self):
        child = identity("archive_member", {"container": subject(self.original), "path": "fixture.txt"},
                         sha256(b"same evidence"), b"derived input")
        observed = self.observe(child, "member")
        envelope, payload = observed["envelope"], observed["payload"]
        forged = seal(kind="source.occurrence", subject_id="source:occurrence:" + "1" * 64, payload=payload,
                      purpose=envelope["purpose"], actor=OBSERVER, policy_epoch=0, created_at=T0,
                      inputs=[link for link in envelope["inputs"] if link["role"] != "container"])
        self.store.records.append(forged)
        self.refused("occurrence_identity_mismatch", self.derive, [subject(forged)])
        self.assertEqual(self.derive([subject(observed)])["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_additional_domains_round_trip_without_changing_original_receipts(self):
        source = [subject(self.first)]
        for domain in ("mathematics", "privacy", "secure_aggregation", "machine_learning"):
            with self.subTest(domain=domain):
                record = self.derive(source, research_domain=domain)
                self.assertEqual(record["payload"]["schema_version"], "1.2.0")
                self.assertEqual(verify_derivation(self.registry, load(canonical(record)), now=T0), record)
        self.assertEqual(self.derive(source, research_domain="cryptography")["payload"]["schema_version"], "1.1.0")
