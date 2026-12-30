"""Task-aware recommendations on synthetic inputs. None run an inference provider."""

from dataclasses import replace
from unittest.mock import Mock

from routing import Offer, compare, components_digest, matrix, route
from routing.eligibility import Eligibility, HostBudget, Limits, Profile
from routing.portfolio import proposal
from routing.registry import decide, registry
from routing.specialists import specialists
from routing_support import arm, grades, invented_offer, sealed, trials
from support import ContractTest, digest, reseal
from trust_support import LATER, T0, T1


class TaskRouting(ContractTest):
    def setUp(self):
        plan = sealed(arm("base"), arm("cand"), arm("cloud", "hosted"))
        done = trials(plan)
        result = compare(plan, done, grades(done, {"base": 0, "cand": 8, "cloud": 0}), created_at=T0)
        plan, result = invented_offer(plan, result)
        self.table = matrix({"coding": Offer(plan, result, [("cand", digest("a")), ("base", digest("b"))], LATER)},
                            created_at=T0, policy_epoch=0)
        self.running = {row["id"]: components_digest(row) for row in plan["payload"]["arms"]}
        self.host = HostBudget(digest("d"), 500, 300, LATER)
        self.qualifies = Mock(return_value=True)
        caps = frozenset({"rust_engineering"})
        profiles = {name: Profile(self.running[name], self.host.identity, LATER, caps, 4096, 9, 5, 9600, weight,
                                  weight, 30, synthetic=False) for name, weight in (("cand", 240), ("base", 180))}
        self.rules = Eligibility(Limits(4096, 10, 5, 9500, caps, True), self.host, profiles, 0, self.qualifies)
        self.book, self.portfolio = specialists(), proposal()

    def choose(self, rules=None, **options):
        return route(self.table, "coding", eligibility=rules or self.rules, **{
            "now": T1, "running": self.running, "accepted": lambda _: None, **options,
        })

    def test_selects_smallest_and_binds_acceptance_to_profile(self):
        for _ in range(32):
            decision = self.choose()
            self.assertEqual((decision.arm, decision.reason), ("base", "allowed_fallback"))
        self.assertEqual(self.qualifies.call_count, 64)  # At most one qualification check per offered arm.
        self.qualifies.assert_any_call(digest("b"), self.rules.profiles["base"], frozenset({"rust_engineering"}), T1)
        self.assertEqual(self.choose(reverted={"base": "critical_regression"}).arm, "cand")
        self.assertEqual(self.choose(replace(self.rules, profiles=dict(reversed(list(self.rules.profiles.items()))))).arm, "base")

    def test_live_evidence_scope_and_resource_pressure(self):
        for changes, reason in (
            ({"context_tokens": 4097}, "context_exceeded"), ({"latency_ms": 8}, "latency_exceeded"),
            ({"confidence_bps": 9601}, "confidence_insufficient"), ({"cost_micros": 4}, "budget_exceeded"),
            ({"evidence_available": False}, "evidence_missing"),
            ({"capabilities": frozenset({"cryptography"})}, "capability_unqualified"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.choose(replace(self.rules, limits=replace(self.rules.limits, **changes))).reason, reason)
        for host, reason in (
            (None, "host_unassessed"), (replace(self.host, expires_at=T1), "host_expired"),
            (replace(self.host, ram_bytes=179), "host_capacity_exceeded"),
            (replace(self.host, accelerator_bytes=29), "host_capacity_exceeded"),
            (replace(self.host, identity=digest("e")), "profile_mismatch"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.choose(replace(self.rules, host=host)).reason, reason)
        self.assertEqual(self.choose(replace(self.rules, policy_epoch=1)).reason, "stale_policy_epoch")

    def test_missing_mock_expired_or_withdrawn_evidence_never_routes(self):
        for changes, reason in (({"synthetic": True}, "profile_unassessed"), ({"expires_at": T1}, "profile_expired"),
                                ({"components": digest("f")}, "profile_mismatch")):
            profiles = {name: replace(profile, **changes) for name, profile in self.rules.profiles.items()}
            self.assertEqual(self.choose(replace(self.rules, profiles=profiles)).reason, reason)
        self.qualifies.return_value = False
        self.assertEqual(self.choose().reason, "capability_unqualified")
        self.assertIsNone(self.choose(replace(self.rules, profiles={}), exportable=True).arm)
        self.table["payload"]["roles"][1]["route"]["placement"] = "hosted"
        self.table = reseal(self.table)
        self.assertEqual(self.choose(exportable=True, reverted={"base": "evidence_withdrawn"}).reason, "export_not_allowed")

    def test_registry_and_explicit_retrieval_tools_or_supervision(self):
        listed = registry(self.book, self.portfolio)
        self.assertEqual(len(listed), 10)
        for row in listed.values():
            self.assertTrue(row["tools"] and row["retrieval"] and row["evaluation"] and row["escalation"])
        options = dict(eligibility=self.rules, now=T1, running=self.running, accepted=lambda _: None)

        def attempt(capability="rust_engineering", **changes):
            return decide(self.book, self.portfolio, capability, self.table, **{**options, **changes})

        self.assertEqual(attempt(allowed=frozenset({"local_model"})).arm, "base")
        self.assertEqual(attempt("unlisted", allowed=frozenset({"supervised_specialist"})).reason, "unsupported_task")
        self.assertEqual(attempt().kind, "abstain")
        self.assertEqual(attempt(allowed=frozenset({"deterministic_tool"}), tools_ready=True).kind, "deterministic_tool")
        self.assertEqual(attempt(allowed=frozenset({"retrieval_only"})).kind, "retrieval_only")
        self.assertEqual(attempt("independent_verification", allowed=frozenset({"local_model", "supervised_specialist"})).kind,
                         "supervised_specialist")
        rules = replace(self.rules, limits=replace(self.rules.limits, capabilities=frozenset({"cryptography"})))
        decision = attempt(eligibility=rules, allowed=frozenset({"local_model"}))
        self.assertEqual((decision.kind, decision.human_review_required), ("abstain", True))
