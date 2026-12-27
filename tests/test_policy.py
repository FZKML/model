"""Rights decisions, inheritance, withdrawal races and stale caches (#9)."""

import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from fzkml_common import ContractError
from fzkml_common.schema import ROOT, schemas
from policy import REASONS, RightsEngine
from rights_support import EXTRA, READER, RightsWorld
from source_support import artifact, git, member, repository, subject
from support import ContractTest, copy, reseal
from trust_boundary import Authority
from trust_support import LATER, T0, T1

OPERATIONS = schemas()["common/defs-1.0.0.json"]["$defs"]["operation"]["enum"]
HOUR_LATER = "2030-01-01T01:01:00Z"


class Rights(ContractTest):
    def setUp(self) -> None:
        self.world = RightsWorld()
        self.addCleanup(self.world.close)
        self.source = self.world.source()

    def decide(self, *sources: Any, now: str = T1, by: str = "reader", **changes: Any) -> Any:
        return self.world.engine.decide(self.world.ask(*(sources or (self.source,)), by=by, **changes), now)

    def expect(self, reason: str, *sources: Any, **changes: Any) -> None:
        decision = self.decide(*sources, **changes)
        self.assertEqual(decision["payload"]["reason"], reason)
        self.assertEqual(decision["payload"]["allowed"], reason == "rights_verified")
        outcome = "ALLOW" if reason == "rights_verified" else "DENY"
        self.assertEqual(decision["envelope"]["decision"]["outcome"], outcome)


class Decisions(Rights):
    def test_no_operation_implies_another(self) -> None:
        for granted in OPERATIONS:
            world = RightsWorld()
            source = world.source()
            world.grant(source, operations=[granted])
            for asked in OPERATIONS:
                with self.subTest(granted=granted, asked=asked):
                    decision = world.engine.decide(world.ask(source, operation=asked), T1)
                    self.assertEqual(decision["payload"]["allowed"], asked == granted)
            world.close()

    def test_every_binding_must_match(self) -> None:
        self.world.grant(self.source)
        self.expect("rights_verified")
        self.expect("principal_not_covered", by="other")
        self.expect("purpose_not_covered", declared_purpose="product")
        self.expect("audience_not_covered", audience="public")
        self.expect("rights_verified", audience="named_principals")
        self.expect("rights_expired", now="2030-06-01T00:00:00Z")

    def test_missing_unverified_and_future_rights(self) -> None:
        self.expect("rights_unknown")
        self.world.grant(self.source, verification="NOT_VERIFIED", proof_digest=None)
        self.expect("rights_not_verified")
        other = self.world.source(b"other", name="other")
        self.world.grant(other, "later", not_before=T1)
        self.expect("rights_not_yet_valid", other, now=T0)

    def test_changed_digest(self) -> None:
        self.world.grant(self.source)
        request = self.world.ask(self.source)["record"]["payload"]["sources"][0]
        self.expect("rights_unknown", sources=[{**request, "artifact_digest": "sha256:" + "0" * 64}])
        self.expect("rights_unknown", sources=[{**request, "revision": "r2"}])
        # The publisher replaced the bytes behind the same revision.
        self.world.source(b"replaced")
        self.expect("rights_conflicting")

    def test_unknown_object_looks_like_missing_rights(self) -> None:
        self.expect("rights_unknown", artifact(b"never registered", name="hidden"))

    def test_conflicting_disputed_and_prohibited(self) -> None:
        self.world.grant(self.source, "ban", effect="prohibit", expires_at=T1, principals=["worker:other"])
        self.expect("rights_prohibited")
        self.world.grant(self.source, "permit")
        self.expect("rights_conflicting")
        other = self.world.source(b"other", name="other")
        self.world.withdraw(other, self.world.grant(other, "disputed"), status="disputed")
        self.expect("rights_conflicting", other)

    def test_withdrawn_prohibition_stops_prohibiting(self) -> None:
        ban = self.world.grant(self.source, "ban", effect="prohibit")
        self.world.grant(self.source, "permit")
        self.world.withdraw(self.source, ban)
        self.expect("rights_verified")

    def test_a_revoked_reviewer_cannot_lift_a_prohibition(self) -> None:
        ban = self.world.grant(self.source, "ban", effect="prohibit")
        self.world.grant(self.source, "permit", by="rights_two")
        self.world.withdraw(self.source, ban)
        self.expect("rights_verified")
        self.world.store.revoke("governance:rights")
        self.expect("rights_conflicting")

    def test_a_revoked_reviewer_cannot_reinstate_a_grant(self) -> None:
        for number, status in enumerate(("withdrawn", "disputed")):
            with self.subTest(status):
                source = self.world.source(status.encode(), name=status)
                first = self.world.grant(source, f"a{number}", by="rights_two")
                self.world.grant(source, f"b{number}", by="rights_two")
                ended = self.world.withdraw(source, first, status=status, by="rights_two")
                again = self.world.withdraw(source, ended, status="active", by=f"rights_{number}")
                self.expect("rights_verified", source)
                self.world.store.revoke(EXTRA[f"rights_{number}"].id)
                denied = "rights_withdrawn" if status == "withdrawn" else "rights_conflicting"
                self.expect(denied, source)
                # A trusted reviewer can still settle it.
                self.world.withdraw(source, again, status="active", by="rights_two")
                self.expect("rights_verified", source)

    def test_a_revoked_reviewers_narrowing_does_not_revive_the_wider_grant(self) -> None:
        wide = self.world.grant(self.source, by="rights_two")
        self.world.grant(self.source, previous=wide, purposes=["other"])
        self.world.store.revoke("governance:rights")
        self.expect("rights_not_verified")

    def test_withdrawal_wins_over_another_permit(self) -> None:
        first = self.world.grant(self.source, "first")
        self.world.grant(self.source, "second")
        self.world.withdraw(self.source, first)
        self.expect("rights_withdrawn")

    def test_narrowed_grant(self) -> None:
        first = self.world.grant(self.source, operations=["retrieval", "rag"])
        self.world.grant(self.source, previous=first, operations=["rag"])
        self.expect("rights_unknown")

    def test_conditions(self) -> None:
        self.world.grant(self.source, conditions=["attribution"], operations=["retrieval", "external_inference"])
        self.expect("condition_not_accepted")
        self.expect("rights_verified", accepted_conditions=["attribution"])
        local = self.world.source(b"local", name="local")
        self.world.grant(local, "local", conditions=["local_processing_only"], operations=["external_inference"])
        self.expect(
            "rights_prohibited", local, operation="external_inference",
            accepted_conditions=["local_processing_only"],
        )

    def test_local_data_never_leaves(self) -> None:
        conditions = ["local_processing_only"]
        self.world.grant(self.source, conditions=conditions, audience="public",
                         operations=["retrieval", "redistribution"])
        self.expect("rights_verified", accepted_conditions=conditions)
        self.expect("rights_prohibited", accepted_conditions=conditions, audience="public")
        self.expect("rights_prohibited", accepted_conditions=conditions, operation="redistribution")

    def test_same_bytes_keep_each_owners_rights(self) -> None:
        theirs = self.world.source(owner="org:beta")
        self.world.grant(self.source)
        self.expect("rights_unknown", theirs)
        self.world.grant(theirs, "ban", effect="prohibit")
        self.expect("rights_verified")
        self.expect("rights_prohibited", theirs)

    def test_decision_expires_with_its_shortest_right(self) -> None:
        self.world.grant(self.source, expires_at="2030-01-01T00:02:00Z")
        self.assertEqual(self.decide()["payload"]["expires_at"], "2030-01-01T00:02:00Z")
        self.refused("lifetime_exceeded", self.world.engine.decide, self.world.ask(self.source), T1, 901)


class Mixed(Rights):
    def test_every_source_must_permit(self) -> None:
        second = self.world.source(b"second", name="second")
        self.world.grant(self.source, "one", conditions=["attribution"])
        self.expect("rights_unknown", self.source, second)
        self.world.grant(second, "two", conditions=["share_alike"], expires_at="2030-01-01T00:05:00Z")
        self.expect("condition_not_accepted", self.source, second, accepted_conditions=["attribution"])
        decision = self.decide(
            self.source, second, accepted_conditions=["attribution", "share_alike"]
        )["payload"]
        self.assertEqual(decision["conditions"], ["attribution", "share_alike"])
        self.assertEqual(decision["expires_at"], "2030-01-01T00:05:00Z")
        self.assertEqual(len(decision["grants"]), 2)

    def test_denial_does_not_name_the_source(self) -> None:
        second = self.world.source(b"second", name="second")
        self.world.grant(self.source)
        decision = self.decide(self.source, second)
        self.assertEqual(decision["payload"]["grants"], [])
        self.assertEqual([i["role"] for i in decision["envelope"]["inputs"]], ["request"])

    def test_restrictions_inherit_but_permission_does_not(self) -> None:
        inner = self.world.add(member(self.source, "a/inner.zip", b"inner"))
        leaf = self.world.add(member(inner, "leaf", b"leaf"))
        self.world.grant(self.source, "outer")
        self.expect("rights_unknown", leaf)
        self.world.grant(leaf, "leaf")
        self.expect("rights_unknown", leaf)
        middle = self.world.grant(inner, "inner")
        self.expect("rights_verified", leaf)
        self.assertEqual(len(self.decide(leaf)["payload"]["grants"]), 3)
        self.world.withdraw(inner, middle)
        self.expect("rights_withdrawn", leaf)

    def test_conflict_in_a_container_denies_its_members(self) -> None:
        leaf = self.world.add(member(self.source, "leaf", b"leaf"))
        self.world.grant(self.source, "outer")
        self.world.grant(leaf, "leaf")
        self.expect("rights_verified", leaf)
        self.world.source(b"replaced")
        self.expect("rights_conflicting", leaf)

    def test_repository_prohibition_covers_its_files(self) -> None:
        repo = self.world.add(repository())
        blob = self.world.add(git("blob", b"x", repo))
        self.world.grant(blob, "blob")
        self.expect("rights_verified", blob)
        self.refused("permit_needs_exact_bytes", self.world.grant, repo, "repo")
        self.world.grant(repo, "repo", effect="prohibit")
        self.expect("rights_prohibited", blob)


class Admission(Rights):
    def test_only_an_independent_rights_reviewer_can_grant(self) -> None:
        statement = self.world.grant_statement
        engine = self.world.engine
        forged = copy(statement(self.source))
        forged["auth"]["mac"] = "0" * 64
        self.refused("unauthenticated", engine.record_grant, forged, T1)
        self.refused("actor_mismatch", engine.record_grant, {
            **statement(self.source), "auth": self.world.authority.sign(
                "reader", statement(self.source)["record"])["auth"],
        }, T1)
        self.refused("role_not_held", engine.record_grant, statement(self.source, by="reader"), T1)
        own = statement(self.source, principals=["governance:rights"])
        self.refused("reviewer_not_independent", engine.record_grant, own, T1)
        unproven = statement(self.source, proof_digest=None)
        self.refused("proof_missing", engine.record_grant, unproven, T1)
        kin = statement(self.source, principals=[READER, "worker:kin"])
        self.refused("reviewer_not_independent", engine.record_grant, kin, T1)
        stranger = statement(self.source, principals=["worker:stranger"])
        self.refused("unknown_principal", engine.record_grant, stranger, T1)
        self.assertEqual(self.world.store.records.count("rights.grant"), 0)

    def test_a_reviewer_who_changed_controller_is_not_independent(self) -> None:
        self.world.store.remember_controller("governance:rights", "org-w")  # Once run by the reader's controller.
        self.refused("reviewer_not_independent", self.world.grant, self.source)
        self.world.grant(self.source, by="rights_two")
        self.expect("rights_verified")

    def test_a_requester_who_changed_controller(self) -> None:
        self.world.store.remember_controller(READER, "org-d")
        self.refused("reviewer_not_independent", self.world.grant, self.source)

    def test_a_controller_shared_later_voids_the_permit(self) -> None:
        self.world.grant(self.source, principals=[READER, "worker:other"])
        decision = self.decide()
        self.world.store.remember_controller(READER, "org-d")
        self.expect("rights_not_verified")
        self.expect("rights_verified", by="other")
        with self.assertRaises(ContractError) as caught, self.world.engine.using(
            decision, principal=READER, operation="retrieval", identity=subject(self.source), now=T1
        ):
            self.fail("must not run")
        self.assertEqual(caught.exception.code, "rights_not_verified")

    def test_an_outer_transaction_cannot_undo_a_withdrawal(self) -> None:
        with self.world.store.transaction():
            self.refused("inside_transaction", self.world.grant, self.source)

    def test_grant_binds_the_registered_bytes(self) -> None:
        self.refused("artifact_mismatch", self.world.grant, self.source, artifact_digest="sha256:" + "0" * 64)
        self.refused("artifact_mismatch", self.world.grant, self.source, revision="r2")
        self.refused("unknown_identity", self.world.grant, artifact(b"new", name="new"))
        grant = self.world.grant(self.source)
        other = self.world.source(b"other", name="other")
        self.refused("grant_rebound", self.world.grant, other, previous=grant)

    def test_requests_are_authenticated(self) -> None:
        self.world.grant(self.source)
        request = copy(self.world.ask(self.source, by="other"))
        request["record"]["envelope"]["actor"]["id"] = READER
        reseal(request["record"])
        self.refused("unauthenticated", self.world.engine.decide, request, T1)


class Use(Rights):
    def setUp(self) -> None:
        super().setUp()
        self.grant = self.world.grant(self.source)
        self.decision = self.decide()

    def use(self, decision: Any = None, now: str = T1, **changes: Any) -> None:
        options = {"principal": READER, "operation": "retrieval", "identity": subject(self.source)}
        with self.world.engine.using(decision or self.decision, now=now, **{**options, **changes}):
            pass

    def test_a_decision_covers_only_what_it_says(self) -> None:
        self.use()
        self.refused("principal_mismatch", self.use, principal="worker:other")
        self.refused("operation_mismatch", self.use, operation="training")
        self.refused("source_mismatch", self.use, identity="source:git_blob:" + "0" * 64)
        self.refused("decision_expired", self.use, now=HOUR_LATER)
        self.refused("decision_expired", self.use, now=T0)
        self.refused("decision_denied", self.use, self.decide(operation="training"))

    def test_a_decision_for_one_operation_serves_no_other(self) -> None:
        self.world.grant(self.source, "all", operations=OPERATIONS)
        for allowed in OPERATIONS:
            decision = self.decide(operation=allowed)
            for wanted in OPERATIONS:
                with self.subTest(allowed=allowed, wanted=wanted):
                    if wanted == allowed:
                        self.use(decision, operation=wanted)
                    else:
                        self.refused("operation_mismatch", self.use, decision, operation=wanted)

    def test_withdrawing_one_operation_leaves_the_others(self) -> None:
        separate = ["storage", "retrieval", "training", "redistribution"]
        grants = {item: self.world.grant(self.source, item, operations=[item]) for item in separate[:1] + separate[2:]}
        decisions = {item: self.decide(operation=item) for item in grants}
        self.world.withdraw(self.source, grants["training"])
        self.refused("rights_withdrawn", self.use, decisions["training"], operation="training")
        for item in ("storage", "redistribution"):
            self.use(decisions[item], operation=item)

    def test_refusals_quote_nothing(self) -> None:
        canary = "zebrafinch-canary-7731"
        source = self.world.source(b"secret", name=canary)
        for sources in ((source,), (artifact(b"new", name=canary),), (self.source, source)):
            self.assertNotIn(canary, str(self.decide(*sources)))
        statement = self.world.grant_statement(source)
        statement["record"]["payload"]["rights_holder"] = canary
        for call, given in ((self.world.engine.record_grant, statement), (self.world.engine.decide, statement)):
            with self.assertRaises(ContractError) as caught:
                call(given, T1)
            self.assertNotIn(canary, f"{caught.exception!r} {caught.exception} {caught.exception.__dict__}")

    def test_edited_or_foreign_decision(self) -> None:
        edited = copy(self.decision)
        edited["payload"]["expires_at"] = LATER
        self.refused("unknown_decision", self.use, edited)
        self.refused("unknown_decision", self.use, reseal(edited))
        for broken in ({}, None, {"envelope": None}, {"envelope": {"digest": []}}, "text"):
            with self.subTest(broken=broken), self.assertRaises(ContractError) as caught:
                with self.world.engine.using(
                    broken, principal=READER, operation="retrieval",  # type: ignore[arg-type]
                    identity=subject(self.source), now=T1,
                ):
                    self.fail("must not run")
            self.assertEqual(caught.exception.code, "unknown_decision")

    def test_restoring_an_old_ledger_keeps_the_withdrawal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store, ledger, backup = (str(Path(directory) / name) for name in ("store", "ledger", "backup"))
            self.world = RightsWorld(store, ledger)
            self.source = self.world.source()
            grant = self.world.grant(self.source)
            decision = self.decide()
            self.world.close()
            shutil.copy(ledger, backup)
            self.world = RightsWorld(store, ledger)
            self.world.withdraw(self.source, grant)
            self.world.close()
            self.world = RightsWorld(store, backup)
            self.addCleanup(self.world.close)
            self.refused("rights_withdrawn", self.use, decision)
            self.expect("rights_withdrawn")

    def test_cached_decision_after_any_change(self) -> None:
        def after(reason: str, change: Any) -> None:
            self.setUp()
            change()
            with self.subTest(reason):
                self.refused(reason, self.use)

        world = lambda: self.world  # noqa: E731
        after("rights_withdrawn", lambda: world().withdraw(self.source, self.grant))
        after("stale_authorization", lambda: world().grant(self.source, "second"))
        after("rights_conflicting", lambda: world().grant(self.source, "ban", effect="prohibit"))
        after("rights_conflicting", lambda: world().source(b"replaced"))
        after("stale_policy_epoch", lambda: world().store.advance_epoch(world().ledger, "synthetic"))
        after("stopped", lambda: world().store.stop("synthetic:incident"))
        after("revoked", lambda: world().store.revoke(READER))
        after("revoked", lambda: world().store.revoke("key:reader"))
        after("revoked", lambda: world().store.revoke(self.decision["envelope"]["digest"]))
        after("revoked", lambda: world().store.revoke(self.decision["envelope"]["inputs"][-1]["digest"]))
        after("rights_not_verified", lambda: world().store.revoke("governance:rights"))

    def test_cached_decision_after_enrolment_ends(self) -> None:
        def reopened(expires: str | None) -> RightsEngine:
            authority = Authority(self.world.store)
            if expires:
                authority.enroll(EXTRA["reader"], "reader", b"reader".ljust(32, b"-"), expires)
            return RightsEngine(self.world.store, self.world.ledger, authority)

        for expires, code in ((None, "unknown_key"), (T1, "expired_authority")):
            self.world.engine = reopened(expires)
            self.refused(code, self.use)

    def test_withdrawal_during_use(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = [str(Path(directory) / name) for name in ("store", "ledger")]
            self.world = RightsWorld(*paths)
            self.addCleanup(self.world.close)
            self.source = self.world.source()
            grant = self.world.grant(self.source)
            decision = self.decide()
            ready, go, done, order = threading.Event(), threading.Event(), threading.Event(), []

            def withdraw() -> None:
                other = RightsWorld(*paths)
                ready.set()
                go.wait(5)
                other.withdraw(self.source, grant)
                order.append("withdrawn")
                other.close()
                done.set()

            thread = threading.Thread(target=withdraw)
            thread.start()
            self.assertTrue(ready.wait(5))
            with self.world.engine.using(
                decision, principal=READER, operation="retrieval", identity=subject(self.source), now=T1
            ):
                go.set()
                self.assertFalse(done.wait(0.3), "withdrawal must wait for the use in progress")
                order.append("used")
            thread.join(10)
            self.assertEqual(order, ["used", "withdrawn"])
            self.refused("rights_withdrawn", self.use, decision)

    def test_failed_use_releases_the_lock(self) -> None:
        with self.assertRaises(RuntimeError), self.world.engine.using(
            self.decision, principal=READER, operation="retrieval", identity=subject(self.source), now=T1
        ):
            raise RuntimeError("synthetic failure")
        self.use()


class Documents(ContractTest):
    def test_every_reason_is_documented_and_tested(self) -> None:
        text = (ROOT / "src/policy/README.md").read_text()
        self.assertEqual(re.findall(r"^\| \d+ \| `([a-z_]+)`", text, re.M), list(REASONS))
        tests = Path(__file__).read_text()
        self.assertEqual([reason for reason in REASONS if f'"{reason}"' not in tests], [])
        self.assertTrue(issubclass(ContractError, ValueError))


class Reinstatement(Rights):
    """Bringing one permission back must not bring back any other."""

    PATHS = ("storage", "retrieval", "training", "redistribution", "acquisition")

    def reinstate(self, first: Any, **changes: Any) -> Any:
        """Withdraw a grant, then record an active revision that differs in ``changes``."""
        ended = self.world.withdraw(self.source, first)
        kept = {k: v for k, v in first["payload"].items() if k != "schema_version"}
        name = first["envelope"]["subject"]["id"].rsplit(":", 1)[1]
        return self.world.grant(self.source, name, previous=ended, **{**kept, **changes})

    def test_only_the_named_operation_comes_back(self) -> None:
        for back in self.PATHS:
            self.setUp()
            everything = {"operations": list(self.PATHS)}
            first = self.world.grant(self.source, "first", **everything)
            self.world.grant(self.source, "second", **everything)
            self.reinstate(first, operations=[back])
            for asked in self.PATHS:
                with self.subTest(back=back, asked=asked):
                    self.expect("rights_verified" if asked == back else "rights_withdrawn", operation=asked)

    def test_only_the_named_principal_purpose_and_audience_come_back(self) -> None:
        wide = {
            "principals": [READER, "worker:other"], "purposes": ["internal_research", "product"],
            "audience": "public",
        }
        for narrow, asked in (
            ({"principals": [READER]}, {"by": "other"}),
            ({"purposes": ["internal_research"]}, {"declared_purpose": "product"}),
            ({"audience": "organization"}, {"audience": "public"}),
        ):
            self.setUp()
            first = self.world.grant(self.source, "first", **wide)
            self.world.grant(self.source, "second", **wide)
            self.reinstate(first, **narrow)
            with self.subTest(**asked):
                self.expect("rights_verified")
                self.expect("rights_withdrawn", **asked)

    def test_someone_the_grant_never_covered_is_not_held_back(self) -> None:
        first = self.world.grant(self.source, "first")
        self.world.grant(self.source, "second", principals=["worker:other"])
        ended = self.world.withdraw(self.source, first)
        self.expect("rights_withdrawn", by="other")
        self.world.withdraw(self.source, ended, status="active")
        self.expect("rights_verified", by="other")

    def test_a_dispute_settled_for_one_operation_stays_for_the_rest(self) -> None:
        both = {"operations": ["retrieval", "training"]}
        first = self.world.grant(self.source, "first", **both)
        self.world.grant(self.source, "second", **both)
        disputed = self.world.withdraw(self.source, first, status="disputed")
        self.world.grant(self.source, "first", previous=disputed, operations=["retrieval"])
        self.expect("rights_verified")
        self.expect("rights_conflicting", operation="training")

    def test_a_prohibition_ends_only_for_the_operations_named(self) -> None:
        both = {"operations": ["training", "redistribution"]}
        for status in ("withdrawn", "active"):
            self.setUp()
            self.world.grant(self.source, "permit", **both)
            ban = self.world.grant(self.source, "ban", effect="prohibit", **both)
            self.world.grant(
                self.source, "ban", previous=ban, effect="prohibit", status=status, operations=["training"]
            )
            with self.subTest(status):
                self.expect("rights_conflicting", operation="redistribution")
                self.expect(
                    "rights_verified" if status == "withdrawn" else "rights_conflicting", operation="training"
                )

    def test_restating_a_prohibition_does_not_reach_an_operation_already_freed(self) -> None:
        self.world.grant(self.source, "permit", operations=["retrieval"])
        ban = self.world.grant(self.source, "ban", effect="prohibit", operations=["retrieval", "training"])
        self.expect("rights_conflicting")
        freed = self.world.grant(
            self.source, "ban", previous=ban, effect="prohibit", status="withdrawn", operations=["retrieval"]
        )
        self.expect("rights_verified")
        again = self.world.grant(
            self.source, "ban", previous=freed, effect="prohibit", operations=["training"]
        )
        self.expect("rights_verified")
        self.world.grant(self.source, "ban", previous=again, effect="prohibit", operations=["retrieval"])
        self.expect("rights_conflicting")

    def test_a_lifted_repository_prohibition_ends_only_where_named(self) -> None:
        repo = self.world.add(repository())
        blob = self.world.add(git("blob", b"x", repo))
        both = {"operations": ["retrieval", "training"]}
        self.world.grant(blob, "blob", **both)
        ban = self.world.grant(repo, "repo", effect="prohibit", **both)
        self.world.grant(repo, "repo", previous=ban, effect="prohibit", status="withdrawn")
        self.expect("rights_verified", blob)
        self.expect("rights_prohibited", blob, operation="training")

    def test_a_later_full_revision_restores_the_rest(self) -> None:
        both = {"operations": ["retrieval", "training"]}
        first = self.world.grant(self.source, "first", **both)
        partial = self.reinstate(first, operations=["retrieval"])
        self.expect("rights_withdrawn", operation="training")
        self.world.grant(self.source, "first", previous=partial, **both)
        self.expect("rights_verified", operation="training")

    def test_reinstating_a_file_leaves_its_container_withdrawn(self) -> None:
        leaf = self.world.add(member(self.source, "leaf", b"leaf"))
        outer = self.world.grant(self.source, "outer")
        inner = self.world.grant(leaf, "inner")
        self.world.withdraw(self.source, outer)
        ended = self.world.withdraw(leaf, inner)
        self.world.withdraw(leaf, ended, status="active")
        self.expect("rights_withdrawn", leaf)

    def test_a_decision_from_before_the_withdrawal_stays_stale(self) -> None:
        first = self.world.grant(self.source, "first")
        decision = self.decide()
        self.reinstate(first)
        with self.assertRaises(ContractError) as caught, self.world.engine.using(
            decision, principal=READER, operation="retrieval", identity=subject(self.source), now=T1
        ):
            self.fail("must not run")
        self.assertEqual(caught.exception.code, "stale_authorization")
