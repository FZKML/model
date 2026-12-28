"""Unblocking a source: fresh evidence, authority, supersession and revocation (#8)."""

import shutil
import tempfile
from pathlib import Path
from typing import Any

from fzkml_common import Ledger, Record, seal
from rights_support import READER, RightsWorld
from source_identity import Registry, Resolutions
from source_support import artifact, git, member, repository, subject
from support import ContractTest, copy, digest, reseal
from trust_boundary import Principal
from trust_support import LATER

ORIGIN = "https://git.invalid/alpha"
OLD, NEW = b"synthetic", b"replaced"


def at(minute: int, day: int = 1) -> str:
    return f"2030-01-{day:02}T00:{minute:02}:00Z"


PEOPLE = {
    "source": Principal("governance:source", "governance", frozenset({"source_reviewer"}), "org-s", LATER),
    "source_two": Principal("governance:source-two", "governance", frozenset({"source_reviewer"}), "org-t", LATER),
    "outside": Principal("worker:source", "retrieval", frozenset({"source_reviewer"}), "org-u", LATER),
    "observer": Principal("worker:observer", "acquisition", frozenset({"observer"}), "org-o", LATER),
    "kin": Principal("governance:kin", "governance", frozenset({"source_reviewer"}), "org-o", LATER),
}


class Recovery(ContractTest):
    def setUp(self) -> None:
        self.open(RightsWorld())
        self.right, self.wrong = self.see(OLD, 0), self.see(NEW, 1)

    def open(self, world: RightsWorld) -> None:
        self.world = world
        self.addCleanup(world.close)
        for name, principal in PEOPLE.items():
            world.authority.enroll(principal, f"src_{name}", name.encode().ljust(32, b"-"), LATER)
        self.resolutions = Resolutions(world.store, world.authority)
        self.registry = world.engine.registry

    def observe(self, record: Record) -> Record:
        return self.registry.observe(record, origin=ORIGIN, audience="public")

    def see(self, content: bytes, minute: int, **options: Any) -> Record:
        record = artifact(content, at=at(minute), policy_epoch=self.world.store.epoch, **options)
        self.observe(record)
        return record

    def statement(
        self, chosen: Record, evidence: Record | None = None, minute: int = 3, by: str = "source",
        **changes: Any,
    ) -> Any:
        payload = chosen["payload"]
        group, conflicts = self.registry.conflict(payload)
        seen = self.registry.occurrences(subject(chosen))
        body = {
            "schema_version": "1.0.0", "status": "active", "selected": subject(chosen),
            "rejected": sorted(group - {subject(chosen)}),
            "conflicts": sorted(item["envelope"]["digest"] for item in conflicts),
            "evidence": (evidence or seen[-1])["envelope"]["digest"], "proof_digest": digest("e"), **changes,
        }
        name = self.registry.conflict_id(payload)
        return self.world.authority.sign(f"src_{by}", seal(
            kind="source.resolution", subject_id=name, payload=body, purpose="governance",
            actor={"id": PEOPLE[by].id, "role": "source_reviewer"},
            policy_epoch=self.world.store.epoch, created_at=at(minute),
            previous=self.world.store.records.head("source.resolution", name),
        ))

    def resolve(
        self, chosen: Record | None = None, content: bytes | None = OLD, minute: int = 3, **options: Any
    ) -> Record:
        statement = self.statement(chosen or self.right, minute=minute, **options)
        return self.resolutions.record(statement, at(minute), content)

    def blocked(self, *records: Record) -> None:
        for record in records:
            self.refused("source_conflict", self.registry.require, subject(record))

    def usable(self, record: Record) -> None:
        self.assertEqual(subject(self.registry.require(subject(record))), subject(record))


class Rules(Recovery):
    def test_only_the_selected_identity_returns(self) -> None:
        self.blocked(self.right, self.wrong)
        self.see(OLD, 2)
        self.blocked(self.right, self.wrong)  # Evidence alone changes nothing.
        self.resolve()
        self.usable(self.right)
        self.blocked(self.wrong)

    def test_either_side_can_be_right(self) -> None:
        self.see(NEW, 2)
        self.resolve(self.wrong, NEW)
        self.usable(self.wrong)
        self.blocked(self.right)

    def test_seeing_the_selected_identity_again_is_consistent(self) -> None:
        self.see(OLD, 2)
        self.resolve()
        self.see(OLD, 4)
        self.assertEqual(self.registry.occurrences(subject(self.right))[-1]["payload"]["status"], "consistent")
        self.usable(self.right)

    def test_old_or_foreign_evidence(self) -> None:
        self.refused("evidence_not_fresh", self.resolve)  # Seen only before the conflict.
        self.see(OLD, 2)
        self.see(NEW, 2, purpose="indexing")
        self.refused("evidence_not_fresh", self.resolve)  # The other side was reported after it.
        fresh = self.registry.occurrences(subject(self.wrong))[-1]
        self.refused("evidence_mismatch", self.resolve, evidence=fresh)
        self.refused("evidence_missing", self.resolve, evidence=self.right)
        self.blocked(self.right)

    def test_evidence_expires_and_must_precede_the_decision(self) -> None:
        self.see(OLD, 2)
        late = self.statement(self.right)
        self.refused("evidence_not_fresh", self.resolutions.record, late, at(3, day=9), OLD)
        self.refused("evidence_not_fresh", self.resolve, minute=1)

    def test_every_report_and_identity_must_be_named(self) -> None:
        self.see(OLD, 2)
        whole = self.statement(self.right)["record"]["payload"]
        self.refused("conflict_changed", self.resolve, conflicts=whole["conflicts"][:1])
        self.refused("conflict_changed", self.resolve, rejected=[])
        waiting = self.statement(self.right)
        self.see(NEW, 2, purpose="indexing")  # Arrives while the reviewer is deciding.
        self.refused("conflict_changed", self.resolutions.record, waiting, at(3), OLD)
        self.blocked(self.right)

    def test_the_bytes_must_match(self) -> None:
        self.see(OLD, 2)
        for content in (None, b"", NEW):
            self.refused("artifact_mismatch", self.resolve, content=content)

    def test_authority(self) -> None:
        self.see(OLD, 2)
        self.refused("reviewer_outside_governance", self.resolve, by="outside")
        self.refused("reviewer_not_independent", self.resolve, by="kin")
        forged = self.statement(self.right)
        forged["auth"]["mac"] = "0" * 64
        self.refused("unauthenticated", self.resolutions.record, forged, at(3), OLD)
        self.world.store.revoke("governance:source")
        self.refused("revoked", self.resolve)
        self.resolve(by="source_two")
        self.usable(self.right)

    def test_a_reviewer_who_changed_controller_is_not_independent(self) -> None:
        self.see(OLD, 2)
        self.world.store.remember_controller("governance:source", "org-o")
        self.refused("reviewer_not_independent", self.resolve)
        self.blocked(self.right)
        self.resolve(by="source_two")
        self.usable(self.right)

    def test_evidence_from_a_revoked_or_unknown_observer(self) -> None:
        self.see(OLD, 2)
        self.world.store.revoke("worker:observer")
        self.refused("revoked", self.resolve)
        stranger = artifact(OLD, at=at(4))
        stranger["envelope"]["actor"]["id"] = "worker:stranger"
        self.observe(reseal(stranger))
        self.refused("unknown_principal", self.resolve, minute=5)

    def test_it_settles_only_its_own_conflict(self) -> None:
        self.see(OLD, 2)
        other = self.see(b"other", 0, name="other")
        self.see(b"other two", 1, name="other")
        statement = self.statement(self.right)
        record = statement["record"]
        moved = seal(
            kind="source.resolution", subject_id=self.registry.conflict_id(other["payload"]),
            payload=record["payload"], purpose="governance", actor=record["envelope"]["actor"],
            policy_epoch=0, created_at=at(3),
        )
        signed = self.world.authority.sign("src_source", moved)
        self.refused("resolution_mismatch", self.resolutions.record, signed, at(3), OLD)
        self.resolve()
        self.blocked(other)

    def test_nothing_to_resolve_or_withdraw(self) -> None:
        calm = self.see(b"calm", 0, name="calm")
        self.refused("nothing_to_resolve", self.resolve, calm, b"calm", conflicts=[digest("a")])
        self.refused("nothing_to_withdraw", self.resolve, status="withdrawn")


class Afterwards(Recovery):
    def setUp(self) -> None:
        super().setUp()
        self.see(OLD, 2)
        self.record = self.resolve()

    def test_a_new_report_blocks_again_until_superseded(self) -> None:
        self.see(NEW, 4)
        self.blocked(self.right, self.wrong)
        self.refused("evidence_not_fresh", self.resolve, minute=5)
        self.see(OLD, 5)
        self.resolve(minute=6)
        self.usable(self.right)
        self.blocked(self.wrong)

    def test_a_later_finding_can_choose_the_other_side(self) -> None:
        self.see(NEW, 5)
        self.resolve(self.wrong, NEW, minute=6)
        self.usable(self.wrong)
        self.blocked(self.right)

    def test_withdrawal_blocks_at_once_and_old_evidence_does_not_return(self) -> None:
        self.resolve(status="withdrawn", content=None, minute=4)
        self.blocked(self.right)
        self.refused("nothing_to_withdraw", self.resolve, status="withdrawn", minute=5)
        self.refused("evidence_already_used", self.resolve, minute=5)
        self.see(OLD, 5)
        self.resolve(minute=6)
        self.usable(self.right)

    def test_a_sighting_from_before_the_withdrawal_is_not_new(self) -> None:
        used = self.world.store.records.get(self.record["payload"]["evidence"])
        self.see(OLD, 4)
        self.resolve(status="withdrawn", content=None, minute=5, evidence=used)
        self.refused("evidence_not_fresh", self.resolve, minute=6)

    def test_revoking_the_reviewer_or_the_record_blocks_again(self) -> None:
        for item in ("governance:source", None):
            self.setUp()
            self.usable(self.right)
            self.world.store.revoke(item or self.record["envelope"]["digest"])
            self.blocked(self.right)

    def test_an_outer_transaction_cannot_undo_a_withdrawal(self) -> None:
        with self.world.store.transaction():
            self.refused("inside_transaction", self.resolve, status="withdrawn", content=None, minute=4)

    def test_a_registry_that_cannot_see_revocations_honours_nothing(self) -> None:
        blind = Registry(self.world.store.records)
        self.refused("source_conflict", blind.require, subject(self.right))


class Parents(Recovery):
    def test_members_return_with_their_container(self) -> None:
        self.see(OLD, 2)
        self.refused("source_conflict", self.observe, member(self.right, "leaf", b"leaf"))
        self.resolve()
        leaf = member(self.right, "leaf", b"leaf")
        self.observe(leaf)
        self.usable(leaf)
        self.see(NEW, 4)
        self.blocked(leaf)

    def test_a_repository_that_changed_owner(self) -> None:
        old, new = repository(), repository("org:beta")
        self.observe(old)
        blob = git("blob", b"x", old)
        self.observe(blob)
        self.observe(new)
        self.blocked(old, new, blob)
        self.observe(self.again(new, 2))
        self.resolve(new, None)
        self.usable(new)
        self.blocked(old, blob)
        moved = git("blob", b"x", new)
        self.observe(moved)
        self.usable(moved)

    @staticmethod
    def again(record: Record, minute: int) -> Record:
        envelope = record["envelope"]
        return seal(
            kind="source.identity", subject_id=envelope["subject"]["id"], payload=record["payload"],
            purpose=envelope["purpose"], actor=envelope["actor"], policy_epoch=0, created_at=at(minute),
        )


class Permissions(Recovery):
    """Unblocking a source is not a permission."""

    def reason(self, source: Record, minute: int = 5, **changes: Any) -> str:
        decision = self.world.engine.decide(self.world.ask(source, **changes), at(minute))
        return str(decision["payload"]["reason"])

    def grant(self, source: Record, name: str, minute: int, **changes: Any) -> Record:
        previous = self.world.store.records.head("rights.grant", f"rights:grant:{name}")
        body = self.world.grant_statement(source, name, **changes)["record"]
        return self.world.engine.record_grant(self.world.signed(
            "rights", "rights.grant", "rights_reviewer",
            {k: v for k, v in body["payload"].items() if k != "schema_version"},
            subject_id=body["envelope"]["subject"]["id"], previous=previous, created_at=at(minute),
        ), at(minute))

    def test_an_earlier_permit_does_not_return(self) -> None:
        self.grant(self.right, "early", 0)
        self.assertEqual(self.reason(self.right), "rights_conflicting")
        self.see(OLD, 2)
        self.resolve()
        self.assertEqual(self.reason(self.right), "rights_not_verified")
        self.grant(self.right, "early", 4)
        self.assertEqual(self.reason(self.right), "rights_verified")
        self.assertEqual(self.reason(self.right, operation="training"), "rights_unknown")
        self.assertEqual(self.reason(self.wrong), "rights_conflicting")

    def test_a_permit_from_before_a_late_admission_does_not_count(self) -> None:
        self.see(OLD, 2)
        signed = self.statement(self.right, minute=3)
        self.grant(self.right, "between", 4)  # Given while the source was still blocked.
        self.resolutions.record(signed, at(6), OLD)
        self.assertEqual(self.reason(self.right, 7), "rights_not_verified")
        self.grant(self.right, "between", 7)
        self.assertEqual(self.reason(self.right, 8), "rights_verified")

    def test_a_permit_signed_before_the_resolution_does_not_count_when_recorded_later(self) -> None:
        self.see(OLD, 2)
        self.resolve(minute=6)
        self.grant(self.right, "older", 5)
        self.assertEqual(self.reason(self.right, 7), "rights_not_verified")

    def test_a_first_report_with_a_wrong_size_cannot_be_settled(self) -> None:
        """A known limit: the size is a stored fact of the identity, and nothing can replace it."""
        true = self.see(b"real", 0, name="sized")
        false = copy(true)
        false["payload"]["artifact"]["size"] += 1
        self.open(RightsWorld())
        self.observe(reseal(false))
        self.observe(true)
        self.see(b"real", 2, name="sized")
        known = self.world.store.records.head("source.identity", subject(true))
        self.refused("artifact_mismatch", self.resolve, known, b"real")
        self.blocked(true)

    def test_a_member_needs_a_new_permit_too(self) -> None:
        self.see(OLD, 2)
        self.resolve()
        leaf = member(self.right, "leaf", b"leaf")
        self.observe(leaf)
        self.grant(self.right, "outer", 4)
        self.grant(leaf, "leaf", 4)
        self.assertEqual(self.reason(leaf), "rights_verified")
        self.see(NEW, 5)
        self.assertEqual(self.reason(leaf, 6), "rights_conflicting")
        self.see(OLD, 6)
        self.resolve(minute=7)
        self.grant(self.right, "outer", 8)
        self.assertEqual(self.reason(leaf, 9), "rights_not_verified")

    def test_withdrawals_and_prohibitions_survive(self) -> None:
        both = {"operations": ["retrieval", "training"]}
        self.world.withdraw(self.right, self.world.grant(self.right, "gone", operations=["training"]))
        self.world.grant(self.right, "ban", effect="prohibit", operations=["redistribution"])
        self.see(OLD, 2)
        self.resolve()
        self.grant(self.right, "new", 4, operations=[*both["operations"], "redistribution"])
        self.assertEqual(self.reason(self.right), "rights_verified")
        self.assertEqual(self.reason(self.right, operation="training"), "rights_withdrawn")
        self.assertEqual(self.reason(self.right, operation="redistribution"), "rights_conflicting")

    def test_a_cached_decision_does_not_return(self) -> None:
        calm = self.see(b"calm", 0, name="calm")
        self.grant(calm, "calm", 0)
        decision = self.world.engine.decide(self.world.ask(calm), at(1))
        self.see(b"noise", 2, name="calm")
        self.see(b"calm", 3, name="calm")
        self.resolve(calm, b"calm", minute=4)

        def use() -> None:
            with self.world.engine.using(
                decision, principal=READER, operation="retrieval", identity=subject(calm), now=at(5)
            ):
                self.fail("must not run")

        self.refused("rights_not_verified", use)


class Restart(Recovery):
    def test_a_restored_product_ledger_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store, ledger, backup = (str(Path(directory) / name) for name in ("store", "ledger", "backup"))
            Ledger(ledger).close()
            shutil.copy(ledger, backup)
            self.open(RightsWorld(store, ledger))
            self.right, self.wrong = self.see(OLD, 0), self.see(NEW, 1)
            self.see(OLD, 2)
            self.resolve()
            self.resolve(status="withdrawn", content=None, minute=4)
            self.world.close()
            self.open(RightsWorld(store, backup))
            self.blocked(self.right, self.wrong)
            self.see(OLD, 5)
            self.resolve(minute=6)
            self.usable(self.right)
