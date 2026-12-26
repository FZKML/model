"""The public-key interface: what a suite must show, and that nothing gets past it unqualified."""

import hashlib
import hmac
from typing import Any

from claim_support import chain, review, sealed
from support import ACTOR, ContractTest, copy, digest, reseal
from trust_support import LATER, PRINCIPALS, T0, T1, T2, World

from claim_graph import AttestedAuthority, Graph, Vector, accept, assess, probe, qualification, traceability
from claim_graph.attestation import REQUIREMENTS, STAND_IN_LIMIT, message
from trust_boundary import GovernanceStore

TOP = "synthetic:claim"
LIBRARY = {"name": "synthetic-library", "version": "1.0.0", "digest": digest("b"), "licence": "none"}


class SyntheticSuite:
    """Has the shape of a public-key suite and no security. The signer's half sits in ``_pairs``."""

    name = "synthetic_suite"
    _pairs = {hashlib.sha256(b"public" + name.encode()).digest(): name.encode() for name in PRINCIPALS}

    @classmethod
    def public(cls, who: str) -> bytes:
        return next(key for key, value in cls._pairs.items() if value == who.encode())

    @staticmethod
    def make(who: str, text: bytes) -> bytes:
        return hmac.new(b"private" + who.encode(), text, hashlib.sha256).digest()

    def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
        who = self._pairs[public_key].decode()  # An unknown key raises, as real parsers do.
        return hmac.compare_digest(self.make(who, message), signature)


def vectors(suite: type[SyntheticSuite] = SyntheticSuite) -> list[Vector]:
    good = suite.make("reviewer", b"one")
    key = suite.public("reviewer")
    return [Vector("good", key, b"one", good), Vector("other", key, b"two", good, valid=False)]


def record(**states: tuple[str, str | None]) -> Any:
    findings = {**{name: ("met", digest("c")) for name in REQUIREMENTS}, **states}
    return qualification("synthetic_suite", LIBRARY, findings, actor=ACTOR, now=T0, policy_epoch=0)


class SuiteTest(ContractTest):
    def test_probe(self) -> None:
        self.assertEqual(probe(SyntheticSuite(), vectors()), [])
        self.refused("vectors_missing", probe, SyntheticSuite(), vectors()[:1])
        self.refused("vectors_missing", probe, SyntheticSuite(), vectors()[1:])

    def test_probe_finds_careless_suites(self) -> None:
        class Truthy(SyntheticSuite):
            def verify(self, public_key: bytes, message: bytes, signature: bytes) -> Any:
                return 1 if super().verify(public_key, message, signature) else 0

        class Prefix(SyntheticSuite):
            def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
                return super().verify(public_key, message, signature[:32])

        class Loose(SyntheticSuite):
            def verify(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
                return True

        self.assertEqual(probe(Truthy(), vectors()), [{"vector": "good", "case": "refused"}])
        self.assertEqual(probe(Prefix(), vectors()), [{"vector": "good", "case": "signature_extended"}])
        found = {row["case"] for row in probe(Loose(), vectors())}
        self.assertLessEqual({"accepted", "key_byte_31", "signature_byte_0", "message_extended"}, found)

    def test_qualification_decides_nothing(self) -> None:
        decision = record()["envelope"]["decision"]
        self.assertEqual((decision["outcome"], decision["reasons"]), ("NO_DECISION", ["approval_missing"]))
        empty = qualification("synthetic_suite", LIBRARY, {}, actor=ACTOR, now=T0, policy_epoch=0)
        self.assertEqual(len(empty["envelope"]["decision"]["reasons"]), len(REQUIREMENTS))
        self.refused("evidence_missing", record, asymmetric=("met", None))
        self.refused("unknown_requirement", record, looks_fine=("met", digest("c")))

    def test_only_a_complete_approved_suite_opens(self) -> None:
        good, store = record(), GovernanceStore(":memory:")
        self.addCleanup(store.close)

        def opened(item: Any, *approved: Any) -> AttestedAuthority:
            digests = frozenset(entry["envelope"]["digest"] for entry in approved)
            return AttestedAuthority(store, SyntheticSuite(), item, digests)

        opened(good, good)
        self.refused("suite_not_approved", opened, good)
        for state in ("unknown", "not_met"):
            short = record(independent_review=(state, None))
            self.refused("suite_not_qualified", opened, short, short)
        fewer = copy(good)
        fewer["payload"]["requirements"].pop()
        fewer = reseal(fewer)
        self.refused("suite_not_qualified", opened, fewer, fewer)
        other = qualification("another_suite", LIBRARY, {}, actor=ACTOR, now=T0, policy_epoch=0)
        self.refused("suite_mismatch", opened, other, other)
        self.refused("wrong_kind", opened, sealed(chain()), good)


class AttestedReview(ContractTest):
    def setUp(self) -> None:
        self.world, self.graph = World(), chain()
        self.addCleanup(self.world.close)
        self.record = record()
        self.authority = AttestedAuthority(
            self.world.store, SyntheticSuite(), self.record, frozenset({self.record["envelope"]["digest"]}))
        for name, principal in PRINCIPALS.items():
            self.authority.enroll(principal, name, SyntheticSuite.public(name), LATER)

    def signed(self, by: str = "reviewer", signer: str | None = None, **auth: Any) -> Any:
        """The review of the stand-in world, signed again with the public-key suite."""
        item = review(self.world, assess(self.graph, TOP, T1), by)["record"]
        text = message("synthetic_suite", by, item["envelope"]["digest"])
        return {"record": item, "auth": {
            "suite": "synthetic_suite", "key_id": by,
            "signature": SyntheticSuite.make(signer or by, text).hex(), **auth}}

    def decide(self, statement: Any, authority: Any = None, **more: Any) -> Any:
        return accept(self.graph, TOP, reviews=[statement], authority=authority or self.authority, now=T1,
                      record=sealed(self.graph), actor=ACTOR, **more)

    def reasons(self, statement: Any, **more: Any) -> list[str]:
        return list(self.decide(statement, **more)["envelope"]["decision"]["reasons"])

    def test_accepted(self) -> None:
        done = self.decide(self.signed(), require_qualified=True)
        self.assertEqual(done["envelope"]["decision"]["outcome"], "PASS")
        self.assertNotIn(STAND_IN_LIMIT, done["payload"]["limitations"])

    def test_the_stand_in_is_named_and_can_be_refused(self) -> None:
        old = review(self.world, assess(self.graph, TOP, T1))
        done = self.decide(old, self.world.authority)
        self.assertEqual(done["envelope"]["decision"]["outcome"], "PASS")
        self.assertIn(STAND_IN_LIMIT, done["payload"]["limitations"])
        self.assertEqual(self.reasons(old, authority=self.world.authority, require_qualified=True),
                         ["signature_not_qualified"])

    def test_forgeries(self) -> None:
        good = self.signed()
        swapped = {**good, "auth": {**good["auth"], "key_id": "same_author"}}
        for bad in (self.signed(signer="agent"), self.signed(signature="00" * 32), swapped,
                    self.signed(suite="other_suite"), self.signed(key_id="nobody")):
            self.assertEqual(self.reasons(bad), ["unauthenticated"])
        # Knowing a public key must not help. The stand-in's own format is refused outright.
        mac = AttestedAuthority._mac(SyntheticSuite.public("reviewer"), "reviewer", good["record"])
        self.assertEqual(self.reasons({"record": good["record"], "auth": {"key_id": "reviewer", "mac": mac}}),
                         ["schema_violation"])
        self.assertEqual(self.reasons(self.signed(signature=mac)), ["unauthenticated"])
        self.refused("signer_is_elsewhere", self.authority.sign, "reviewer", good["record"])

    def test_the_rules_of_the_trust_boundary_still_hold(self) -> None:
        self.assertEqual(self.reasons(self.signed("same_author")), ["reviewer_not_independent"])
        good = self.signed()
        self.world.store.revoke("key:reviewer")
        self.assertEqual(self.reasons(good), ["revoked"])

    def test_a_revoked_suite_stops_everything(self) -> None:
        good = self.signed()
        self.world.store.revoke(self.record["envelope"]["digest"])
        self.assertEqual(self.reasons(good), ["suite_revoked"])


class TraceTest(ContractTest):
    def row(self, graph: Graph) -> Any:
        return next(row for row in traceability(graph, T1) if row["claim"] == TOP)

    def test_complete_chain(self) -> None:
        row = self.row(chain())
        self.assertEqual({p["node"]: p["state"] for p in row["places"]}, {
            "synthetic:code": "current", "synthetic:spec": "current", "synthetic:cases": "current"})
        self.assertEqual(row["gaps"], [])
        self.assertEqual({e["node"]: e["why_not"] for e in row["evidence"]},
                         {"synthetic:paper": "method_insufficient", "synthetic:run": "counts"})

    def test_gaps(self) -> None:
        graph = chain()
        def without(*names: str) -> Graph:
            gone = {f"synthetic:{name}" for name in names}
            return Graph([n for n in graph.nodes.values() if n["id"] not in gone],
                         [e for e in graph.edges if not {e["from"], e["to"]} & gone])

        self.assertEqual(self.row(without("run", "rerun"))["gaps"],
                         ["no_implementation", "no_run", "no_specification"])
        self.assertEqual(self.row(without("code"))["gaps"], ["no_implementation", "no_specification"])
        moved = [{**n, "digest": digest("e")} if n["id"] == "synthetic:code" else n for n in graph.nodes.values()]
        self.assertEqual(self.row(Graph(moved, graph.edges))["gaps"], ["place_changed"])
        failed = [{**n, "outcome": "FAIL"} if n["id"] == "synthetic:run" else n for n in graph.nodes.values()]
        self.assertEqual(self.row(Graph(failed, graph.edges))["gaps"], ["no_passing_run"])
