"""Is a first local comparison ready, and does the switched-off runner stay off? (#162) Every model here is invented."""

import ast
import socket
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

import model_manifest
from capacity_support import cell, host
from fzkml_common import ContractError, Record, canonical, load
from model_manifest import Verifier
from model_manifest.pilot import Arm, Material, check_lock, preflight, workload_digest
from model_manifest.runner import Answered, Counted, LocalRunner, RecordedRunner, Recording, rehearse
from model_support import ref
from pilot_support import SECRET, PilotWorld, lock
from source_support import subject
from support import ContractTest, digest
from trust_boundary import Principal
from trust_support import LATER, PRINCIPALS, T1


def codes(record: Record) -> dict[str, tuple[str, str]]:
    """What is not settled, as check or check/arm."""
    return {
        item["check"] + (f"/{item['arm']}" if item["arm"] else ""): (item["state"], item["code"])
        for item in record["payload"]["checks"] if item["state"] != "settled"
    }


class PilotTest(ContractTest):
    rights = True
    """False leaves out the rights of each file, which take most of the time, where a test is about something else."""

    def setUp(self) -> None:
        if not self.rights:
            skipped = mock.patch.object(Verifier, "rights")
            skipped.start()
            self.addCleanup(skipped.stop)
        self.world = PilotWorld()
        self.addCleanup(self.world.close)

    def finds(self, expected: dict[str, tuple[str, str]], now: str = T1, **changes: Any) -> None:
        record = self.world.look(now, **changes)
        self.assertEqual(codes(record), expected)
        status = "DENIED" if any(state == "denied" for state, _ in expected.values()) else "UNKNOWN"
        self.assertEqual(record["payload"]["status"], status)
        self.assertFalse(record["payload"]["authorizes_activation"])

    def with_arm(self, role: str, **changes: Any) -> dict[str, Arm]:
        return {**self.world.collected, role: replace(self.world.collected[role], **changes)}


class Preflight(PilotTest):
    def test_everything_present_allows_a_rehearsal_only(self) -> None:
        record = load(canonical(self.world.look()))
        body = record["payload"]
        self.assertEqual((body["status"], codes(record), len(body["checks"])), ("REHEARSAL_ONLY", {}, 19))
        self.assertEqual((body["authorizes_activation"], body["executed"], record["envelope"]["decision"]["outcome"]), (False, False, "NO_DECISION"))
        self.assertEqual(canonical(record), canonical(self.world.look()))
        self.assertNotIn(SECRET.encode(), canonical(record))

    def test_nothing_collected_is_unknown_and_not_refused(self) -> None:
        record = preflight(self.world.plan, Material(), self.world.verifier, T1)
        self.assertEqual(record["payload"]["status"], "UNKNOWN")
        self.assertEqual({state for state, _ in codes(record).values()}, {"unknown"})
        self.assertEqual(len(codes(record)), 18)

    def test_each_missing_part(self) -> None:
        self.finds({"manifest/coding": ("unknown", "not_provided")}, arms=self.with_arm("coding", attestation=None))
        self.finds({"revision/coding": ("unknown", "not_provided")}, arms=self.with_arm("coding", candidate=None))
        self.finds({"capacity/generalist": ("unknown", "not_provided")}, arms=self.with_arm("generalist", layout=None))
        self.finds({"review": ("unknown", "review_missing")}, review=None)
        self.finds({"permission": ("unknown", "not_provided")}, permission=None)
        self.finds({"host": ("unknown", "host_not_qualified")}, host_approval=self.world.approve(qualification=None))
        rights = {key: value for key, value in self.world.material.rights.items() if key[1] != "rag"}
        self.finds({"sources": ("unknown", "rights_missing")}, rights=rights)
        parts = self.world.collected["coding"].manifest["payload"]["components"]
        name = next(item["identity"] for item in parts if item["role"] == "weights")
        rights = {key: value for key, value in self.world.material.rights.items() if key[0] != name}
        self.finds({"rights/coding": ("unknown", "rights_missing")}, rights=rights)

    def test_withdrawn_rights_and_revoked_people(self) -> None:
        self.world.store.revoke("reader")
        self.assertEqual(codes(self.world.look()), {})
        self.world.store.revoke(self.world.material.rights[subject(self.world.passage), "rag"]["envelope"]["digest"])
        self.finds({"sources": ("denied", "revoked")})
        self.world.store.revoke("governance:owner")
        self.assertEqual(codes(self.world.look())["permission"], ("denied", "revoked"))


class Conditions(PilotTest):
    """Time, policy, host and memory."""

    rights = False

    def test_time(self) -> None:
        after = "2030-02-01T00:00:00Z"
        found = codes(self.world.look(after))
        self.assertEqual((found["plan"], found["host"], found["review"], found["permission"]), (
            ("denied", "plan_expired"), ("denied", "host_expired"), ("denied", "review_expired"), ("denied", "permission_expired"),
        ))
        self.assertIn("plan", codes(self.world.look("2029-12-31T00:00:00Z")))
        expired = {"host": ("denied", "host_expired"), "engine/coding": ("denied", "host_expired"), "engine/generalist": ("denied", "host_expired")}
        self.finds(expired, host_approval=self.world.approve(expires_at=T1))
        self.world.host = host(expires_at=T1)
        self.world.replan()
        approval = self.world.approve()
        capacity = {f"capacity/{role}": ("unknown", "capacity_unassessed") for role in ("coding", "generalist")}
        self.finds({"host": ("denied", "host_expired"), **capacity}, host=self.world.host, host_approval=approval)

    def test_a_later_policy_or_a_stop(self) -> None:
        self.world.store.stop("incident-1")
        self.assertEqual(codes(self.world.look())["plan"], ("denied", "stopped"))
        self.world.store.advance_epoch(self.world.ledger, "synthetic")
        found = codes(self.world.look())
        for name in ("plan", "host", "permission", "review"):
            self.assertEqual(found[name], ("denied", "stale_policy_epoch"), name)

    def test_another_host(self) -> None:
        found = codes(self.world.look(host=host(headroom_percent=11)))
        self.assertEqual((found["host"], found["capacity/coding"]), (("denied", "host_mismatch"),) * 2)
        found = codes(self.world.look(host_approval=self.world.approve(host=digest("9"))))
        self.assertEqual((found["host"], found["engine/coding"]), (("denied", "host_mismatch"),) * 2)

    def test_too_little_memory(self) -> None:
        self.world.host = host(accelerator_bytes=cell(1_500_000))
        self.world.replan()
        capacity = {f"capacity/{role}": ("denied", "capacity_exceeded") for role in ("coding", "generalist")}
        self.finds(capacity, host=self.world.host, host_approval=self.world.approve())

    def test_layouts(self) -> None:
        body = self.world.collected["coding"].manifest["payload"]
        self.finds({"capacity/coding": ("denied", "layout_mismatch")}, arms=self.with_arm("coding", layout=self.world.layout(body, mapped_bytes=cell(0))))
        for changes, expected in (
            ({"build": digest("9")}, ("denied", "layout_mismatch")), ({"runtime": digest("9")}, ("denied", "layout_mismatch")),
            ({"precision": "int4"}, ("denied", "layout_mismatch")), ({"precision": None}, ("unknown", "capacity_unassessed")),
            ({"cache": None}, ("unknown", "capacity_unassessed")), ({"weights_bytes": cell(1)}, ("denied", "weights_understated")),
        ):
            layout = self.world.layout(body, **changes)
            other = self.world.arm("generalist")
            self.world.replan(arms=[self.world.arm("coding", layout=layout["envelope"]["digest"]), other])
            self.finds({"capacity/coding": expected}, arms=self.with_arm("coding", layout=layout))


class Parts(PilotTest):
    """A plan that names something else than what was collected."""

    rights = False

    def planned(self, role: str = "coding", **changes: Any) -> None:
        self.world.replan(arms=[self.world.arm(name, **(changes if name == role else {})) for name in ("coding", "generalist")])

    def test_what_the_plan_pins(self) -> None:
        nine = digest("9")
        for changes, expected in (
            ({"build": nine}, {"manifest": "build_mismatch", "capacity": "layout_mismatch"}),
            ({"revision": "9" * 40}, {"revision": "revision_mismatch"}),
            ({"candidate": {"id": "candidate:other", "digest": nine}}, {"revision": "revision_mismatch"}),
            ({"tokenizer": nine}, {"tokenizer": "tokenizer_mismatch"}),
            ({"template": nine}, {"tokenizer": "template_mismatch"}),
            ({"runtime": nine}, {"engine": "runtime_drift", "capacity": "layout_mismatch"}),
            ({"precision": "int4"}, {"quantization": "precision_mismatch", "capacity": "layout_mismatch"}),
        ):
            self.planned(**changes)
            self.finds({f"{check}/coding": ("denied", code) for check, code in expected.items()})
        self.planned("generalist", precision="int8")
        self.assertEqual(codes(self.world.look())["quantization/generalist"], ("denied", "precision_mismatch"))
        self.planned(engine_lock=nine)
        self.finds({"engine/coding": ("unknown", "engine_lock_missing")})

    def test_a_swapped_manifest(self) -> None:
        other = self.world.collected["generalist"].manifest
        found = codes(self.world.look(arms=self.with_arm("coding", manifest=other)))
        self.assertEqual({code for _, code in found.values()}, {"manifest_mismatch"})

    def test_a_swapped_tokenizer(self) -> None:
        """The build declares its old tokenizer while it contains another one."""
        given = self.world.collected["generalist"]
        body = {**given.manifest["payload"], "components": [
            self.world.part("other", item["name"]) if item["name"] == "tokenizer.json" else item for item in given.manifest["payload"]["components"]
        ]}
        manifest = self.world.manifest(body, "swapped")
        self.world.collected["generalist"] = Arm(manifest, self.world.attest(manifest), given.candidate, self.world.layout(body))
        self.world.replan()
        found = codes(self.world.look(arms=self.world.collected))
        self.assertEqual(found["manifest/generalist"], ("denied", "tokenizer_mismatch"))
        self.assertEqual(found["tokenizer/generalist"], ("denied", "tokenizer_mismatch"))
        self.assertEqual(found["revision/generalist"], ("denied", "not_the_candidate"))

    def replaced(self, role: str, **changes: Any) -> dict[str, tuple[str, str]]:
        """The same build with something else in its manifest, planned and attested again."""
        given = self.world.collected[role]
        body = self.world.bind({**given.manifest["payload"], **changes})
        manifest = self.world.manifest(body, "changed")
        self.world.collected[role] = Arm(manifest, self.world.attest(manifest), given.candidate, self.world.layout(body))
        self.world.replan()
        return codes(self.world.look(arms=self.world.collected))

    def test_where_a_converted_build_comes_from(self) -> None:
        body = self.world.collected["coding"].manifest["payload"]
        found = self.replaced("coding", quantization={**body["quantization"], "source_weights_digest": digest("9")})
        self.assertEqual(found, {"quantization/coding": ("denied", "quantizer_mismatch")})
        found = self.replaced("coding", quantization=body["quantization"], base_model=None)
        self.assertEqual(found, {name: ("unknown", "base_manifest_missing") for name in ("quantization/coding", "revision/coding")})

    def test_a_build_without_a_template(self) -> None:
        parts = self.world.collected["generalist"].manifest["payload"]["components"]
        kept = [item for item in parts if item["role"] not in ("chat_template", "tokenizer_config")]
        found = self.replaced("generalist", components=kept)
        self.assertEqual(found["tokenizer/generalist"], ("denied", "template_missing"))

    def test_engine_drift(self) -> None:
        both = ("engine/coding", "engine/generalist")
        engine = self.world.approve()["record"]["payload"]["engines"][0]
        for changed in ({"engine_lock": digest("9")}, {"runtime": digest("9")}):
            self.finds({name: ("denied", "runtime_drift") for name in both}, host_approval=self.world.approve(engines=[{**engine, **changed}]))

    def test_locks(self) -> None:
        runtime = digest("5")
        check_lock(lock(runtime), runtime)
        self.refused("runtime_drift", check_lock, lock(digest("6")), runtime)
        one = {"name": "alpha", "version": "1.2.0", "digest": digest("1")}
        for packages in (
            [], [{**one, "version": ">=1.2"}], [{**one, "version": "1.*"}], [{**one, "version": ""}], [{**one, "version": 1}], [{**one, "digest": "sha256:1"}],
            [{**one, "digest": "sha256:" + "X" * 64}], [one, one], [{**one, "name": "beta"}, one], [{"name": "alpha", "version": "1.2.0"}], [{**one, "url": "x"}], None, [1],
        ):
            self.refused("engine_not_locked", check_lock, lock(runtime, packages=packages), runtime)
        for content in (b"", b"{", b"[]", b"1", lock(runtime, more=1), b"\xff"):
            self.refused("engine_not_locked", check_lock, content, runtime)

    def test_plans(self) -> None:
        arms = [self.world.arm(role) for role in ("coding", "generalist")]
        self.refused("arm_missing", self.world.planned, arms=arms[::-1])
        self.refused("arm_missing", self.world.planned, arms=[arms[0], {**arms[1], "role": "coding"}])
        self.refused("same_build_twice", self.world.planned, arms=[arms[0], {**arms[0], "role": "generalist"}])
        self.refused("wrong_record_kind", preflight, self.world.host, Material(), self.world.verifier, T1)


class People(PilotTest):
    rights = False

    def test_who_may_say_it(self) -> None:
        self.finds({"permission": ("denied", "role_not_held")}, permission=self.world.permit(by="issuer"))
        self.finds({"permission": ("denied", "permission_mismatch")}, permission=self.world.permit(plan={"id": "model:other", "digest": digest("9")}))
        self.finds({"permission": ("denied", "unauthenticated")}, permission={
            "record": self.world.material.permission["record"], "auth": self.world.material.review["auth"]})
        self.refused("schema_violation", self.world.permit, mode="live")
        for broken in ({}, {"record": None}, "yes", 1):
            found = codes(self.world.look(permission=broken))
            self.assertEqual((found["permission"][0], found["review"]), ("denied", ("denied", "malformed_input")))

    def test_an_owner_outside_governance(self) -> None:
        outside = Principal("worker:owner", "execution", frozenset({"policy_owner"}), "org-z", LATER)
        self.world.authority.enroll(outside, "outside", b"outside".ljust(32, b"-"), LATER)
        with mock.patch.dict(PRINCIPALS, outside=outside):
            self.finds({"permission": ("denied", "owner_outside_governance")}, permission=self.world.permit(by="outside"))

    def test_the_reviewer_is_nobody_involved(self) -> None:
        self.finds({"review": ("denied", "reviewer_not_independent")}, review=self.world.reviewed(by="same_author"))
        self.finds({"review": ("denied", "reviewer_outside_governance")}, review=self.world.reviewed(by="worker_reviewer"))
        self.finds({"review": ("denied", "review_not_passed")}, review=self.world.reviewed(outcome="FAIL"))
        self.finds({"review": ("denied", "review_mismatch")}, review=self.world.reviewed(resource=ref(self.world.host)))

    def test_nobody_reviews_their_own_permission_or_host(self) -> None:
        kin = Principal("governance:kin", "governance", frozenset({"policy_owner"}), "org-c", LATER)
        self.world.authority.enroll(kin, "kin_owner", b"kin_owner".ljust(32, b"-"), LATER)
        with mock.patch.dict(PRINCIPALS, {"kin_owner": kin}):
            for name, made in (("permission", self.world.permit), ("host_approval", self.world.approve)):
                self.finds({"review": ("denied", "reviewer_not_independent")}, **{name: made(by="kin_owner")})


class Rehearsals(PilotTest):
    rights = False

    def test_the_same_requests_for_every_arm(self) -> None:
        done = self.world.go()
        body = load(canonical(done.record))["payload"]
        self.assertEqual([(item["role"], item["start"], item["asked"], item["answered"]) for item in body["arms"]], [
            ("coding", "cold", 2, 2), ("coding", "warm", 4, 4), ("generalist", "cold", 2, 2), ("generalist", "warm", 4, 4),
        ])
        self.assertEqual((body["executed"], body["measured"], body["recorded"], body["failures"], len(done.answers)), (False, None, True, [], 12))
        self.assertNotIn(SECRET.encode(), canonical(done.record))
        self.assertNotIn(SECRET, repr(done))

    def test_a_permission_works_once(self) -> None:
        self.world.go()
        self.refused("permission_replayed", self.world.go)
        self.assertTrue(self.world.go(permission=self.world.permit(nonce="1" * 32)).record)

    def test_repeated_reports_are_the_same(self) -> None:
        again = PilotWorld()
        self.addCleanup(again.close)
        self.assertEqual(canonical(again.go().record), canonical(self.world.go().record))

    def test_a_refused_rehearsal_keeps_the_permission(self) -> None:
        self.refused("preflight_not_passed", self.world.go, review=None)
        self.refused("preflight_not_passed", self.world.go, review=self.world.reviewed(outcome="FAIL"))
        self.refused("execution_disabled", self.world.go, LocalRunner())
        self.assertTrue(self.world.go().record)

    def test_only_the_recorded_runner(self) -> None:
        class Reaching(RecordedRunner):
            pass

        good = self.world.recorded()
        for runner in (LocalRunner(), Reaching({}, {}), mock.Mock(wraps=good), object()):
            self.refused("execution_disabled", self.world.go, runner)
        for work in (LocalRunner().load, LocalRunner().count, LocalRunner().generate):
            self.refused("execution_disabled", work, "coding", "cold")

    def test_failures_are_named_and_carry_no_text(self) -> None:
        world, good = self.world, self.world.good("coding")
        served = world.served("coding")
        cases: list[tuple[str, str, Recording]] = []
        for name in ("build", "tokenizer", "template", "runtime", "engine_lock", "host"):
            other = world.served("coding", **{name: digest("9")})
            cases.append(("count", "identity_changed", replace(good, counted=Counted(other, 10))))
            cases.append(("reply", "identity_changed", world.good("coding", served=other)))
        for changes, code in (
            ({"input_tokens": 9}, "token_count_mismatch"), ({"output_tokens": 17}, "reply_too_large"), ({"finish": "length"}, "reply_truncated"),
            ({"finish": SECRET}, "malformed_reply"), ({"output_tokens": -1}, "malformed_reply"), ({"text": None}, "malformed_reply"),
        ):
            cases.append(("reply", code, world.good("coding", **changes)))
        for tokens, code in ((2033, "context_exceeded"), (0, "malformed_reply"), (True, "malformed_reply")):
            cases.append(("count", code, replace(good, counted=Counted(served, tokens))))
        for error, code in (
            (ContractError("out_of_memory"), "out_of_memory"), (ContractError("private_marker"), "runner_failed"), (RuntimeError(SECRET), "runner_failed"),
        ):
            cases.append(("generate", code, replace(good, answered=error)))
            cases.append(("count", code, replace(good, counted=error)))
        fits = Recording(Counted(served, 2032), Answered(served, "stop", "", 2032, 16))
        world.ask_more(len(cases) + 1)
        done = world.go(world.recorded("coding", *(item for *_, item in cases), fits))
        body = done.record["payload"]
        asked = [item["envelope"]["digest"] for item in world.asked["coding"]]
        self.assertEqual([(item["request"], item["stage"], item["code"]) for item in body["failures"]], [
            (request, stage, code) for request, (stage, code, _) in zip(asked[:-1], cases, strict=True)] * 3)
        self.assertEqual({(item["role"], item["start"], item["attempt"]) for item in body["failures"]}, {("coding", "cold", 1), ("coding", "warm", 1), ("coding", "warm", 2)})
        # The other arm is not asked more often, and its answers are not used instead.
        size = len(asked)
        self.assertEqual([(item["asked"], item["answered"], item["failed"]) for item in body["arms"]], [
            (size, 1, size - 1), (2 * size, 2, 2 * size - 2), (size, size, 0), (2 * size, 2 * size, 0)])
        self.assertEqual({key[3] for key in done.answers if key[0] == "coding"}, {asked[-1]})
        self.assertNotIn(SECRET.encode(), canonical(done.record))
        self.assertNotIn(b"private_marker", canonical(done.record))

    def test_another_model_was_loaded(self) -> None:
        for number, (loaded, code) in enumerate((
            (self.world.served("generalist"), "identity_mismatch"), (RuntimeError(SECRET), "runner_failed"), (ContractError("no_recording"), "no_recording"),
        )):
            done = self.world.go(self.world.recorded(coding=loaded), permission=self.world.permit(nonce=f"{number:032x}"))
            failures = done.record["payload"]["failures"]
            self.assertEqual({(item["role"], item["stage"], item["code"]) for item in failures}, {("coding", "load", code)})
            self.assertEqual((len(failures), {key[0] for key in done.answers}), (6, {"generalist"}))

    def test_unequal_work_is_refused(self) -> None:
        world, asked = self.world, self.world.asked
        others = (
            {"coding": asked["coding"]}, {**asked, "coding": asked["coding"][:1]}, {**asked, "coding": asked["coding"][::-1]},
            {**asked, "coding": [asked["coding"][0], world.request("coding", 2, max_output_tokens=15)]},
        )
        for requests in others:
            self.refused("unequal_workload", rehearse, world.plan, world.material, world.verifier, world.recorded(), requests, T1)
        self.refused("wrong_record_kind", workload_digest, [world.host])
        self.assertTrue(world.go().record)

    def test_requests_stay_inside_the_plan(self) -> None:
        world = self.world
        for changes, code in (({"sources": ["source:other"]}, "source_not_planned"), ({"max_output_tokens": 17}, "budget_exceeded")):
            world.asked = {role: [world.request(role, number, **changes) for number in (1, 2)] for role in world.collected}
            world.replan()
            self.refused(code, world.go)
        world.asked = {role: [world.request(role, 1)] * 2 for role in world.collected}
        world.replan()
        self.refused("repeated_request", world.go)


class Offline(PilotTest):
    def test_no_connection_is_even_tried(self) -> None:
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")):
            self.assertTrue(self.world.go().record)

    def test_nothing_that_could_start_or_fetch_is_imported(self) -> None:
        for name in ("pilot.py", "runner.py"):
            tree = ast.parse((Path(model_manifest.__file__).parent / name).read_text())
            found = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
            found |= {str(node.module).split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and not node.level}
            self.assertLessEqual(found, {"collections", "dataclasses", "fzkml_common", "json", "observability", "trust_boundary", "typing"})


if __name__ == "__main__":
    unittest.main()
