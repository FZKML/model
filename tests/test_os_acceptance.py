"""Acceptance of OS records by the real verifier (#24) and reviewer register (#6), with invented people."""

import unittest
from typing import Any

from fzkml_common import Record, canonical, sha256
from gen import isolation, machine, native, unsafe
from os_assurance.acceptance import DOMAINS, OS, Verdict
from os_assurance.boot import classify
from support import NOW, ContractTest, copy, reseal
from trust_support import LATER, T0, T1
from verdict_support import YEAR, VerdictWorld

COMMIT = "a" * 40
RUN = isolation.RUNS["emulator"]
CONTROL = "wx_exclusive"


class Case(ContractTest):
    def judged(
        self, *named: Record, domains: tuple[str, ...] = ("kernel",), environment: str = "emulated",
        subject: dict[str, str] | None = None, by: str = "tests_pass",
    ) -> dict[str, Any]:
        """A passing verdict with these records as artifacts of one requirement, in a world of its own."""
        world = VerdictWorld()
        self.addCleanup(world.close)
        subject = subject or {"repository": OS, "commit": COMMIT}
        # Invented: the owners of the OS have not published a path map.
        world.register.maps = {subject["repository"]: {"README.md": list(domains)}}
        rule = {"max_age_seconds": YEAR, "environment": environment}
        policy = world.set_policy(repository=subject["repository"], review_domains=list(domains),
                                  requirements=[{"id": name, **rule} for name in ("tests_pass", "schemas_closed")])
        log = b"synthetic log"
        files = {sha256(data): data for data in (*map(canonical, named), log)}
        evidence = [
            world.evidence(name, subject=subject, environment=environment, artifacts=[
                {"name": f"file-{index}", "digest": item, "bytes": len(files[item])}
                for index, item in enumerate(files) if files[item] == log or name == by
            ]) for name in ("tests_pass", "schemas_closed")
        ]
        world.register.appoint(world.appointment("reviewer", domains), T0)
        digests = sorted(item["record"]["envelope"]["digest"] for item in evidence)
        world.register.request(world.request(evidence=digests, repository=subject["repository"], domains=list(domains),
                                             head_commit=subject["commit"], paths=["README.md"]), T0)
        world.register.decide(world.decision(evidence=digests, domains=list(domains)), T1)
        decision = world.judge(evidence, policy=policy, subject=subject, current_commit=subject["commit"],
                               artifacts=files, review="synthetic:review:1",
                               inventory=world.inventory(evidence, subject=subject))
        self.assertEqual(decision["envelope"]["decision"]["outcome"], "PASS")
        self.world = world
        return {"verifier": world.verifier, "decision": decision, "policy": policy["record"],
                "evidence": [item["record"] for item in evidence], "scope": "unit", "requirement": "tests_pass",
                "current_commit": subject["commit"], "now": T1, "runs": [RUN, native.MACHINE]}


class Accepted(Case):
    def test_each_kind_with_its_own_domains(self) -> None:
        hosted = native.execute(native.hosted())
        inventory, _ = unsafe.pair()
        for record, options in (
            (RUN, {"domains": ("hardware",)}),
            (isolation.RUNS["physical"], {"domains": ("hardware",), "environment": "physical"}),
            (isolation.observe(CONTROL), {}),
            (native.execute(native.native()), {"domains": ("arithmetic", "kernel")}),
            (hosted, {"domains": ("arithmetic", "kernel"), "environment": "hosted", "subject": {
                "repository": native.CORE, "commit": native.REVISION}}),
            (inventory, {"domains": ("rust_unsafe",), "environment": "hosted", "subject": {
                "repository": unsafe.REPOSITORY, "commit": inventory["payload"]["commit"]}}),
        ):
            with self.subTest(kind=record["envelope"]["kind"], environment=options.get("environment")):
                self.assertTrue(Verdict(**self.judged(record, **options)).accepts(record))
                # The same verdict from people of another field is no answer.
                needed = DOMAINS[record["envelope"]["kind"]]
                for domains in (("software",), *((item,) for item in needed if len(needed) > 1)):
                    self.assertFalse(Verdict(**self.judged(record, **{**options, "domains": domains})).accepts(record))

    def test_it_reaches_the_modules(self) -> None:
        found = classify(RUN, claimed="FUNCTIONAL_MILESTONES", created_at=NOW,
                         acceptance=Verdict(**self.judged(RUN, domains=("hardware",))))
        self.assertEqual(found["envelope"]["decision"]["outcome"], "PASS")
        seen = isolation.observe(CONTROL)
        table = isolation.table(observations=[seen], acceptance=Verdict(**self.judged(seen)))
        states = {row["control"]: row["state"] for row in table["payload"]["controls"]}
        self.assertEqual(states[CONTROL], "INDEPENDENTLY_VERIFIED")
        self.assertEqual({state for name, state in states.items() if name != CONTROL}, {"UNKNOWN"})
        self.assertEqual(table["envelope"]["decision"]["outcome"], "NO_DECISION")


class Refused(Case):
    def setUp(self) -> None:
        self.seen = isolation.observe(CONTROL)
        self.good = self.judged(self.seen)

    def no(self, record: Record | None = None, **changes: Any) -> None:
        self.assertFalse(Verdict(**{**self.good, **changes}).accepts(record or self.seen), changes)

    def test_another_question_time_or_record(self) -> None:
        self.assertTrue(Verdict(**self.good).accepts(self.seen))
        self.no(scope="other")
        self.no(requirement="schemas_closed")
        self.no(requirement="unknown")
        self.no(current_commit="f" * 40)
        self.no(now=LATER)
        self.no(evidence=[])
        self.no(isolation.observe("ipc_rights_checked"))
        self.no(isolation.observe(CONTROL, result="VIOLATED"))
        self.no(RUN)  # What the observation came from was not itself an artifact.

    def test_an_observation_without_its_run(self) -> None:
        self.no(runs=[])
        self.no(runs=[isolation.RUNS["physical"]])
        self.no(runs=[self.good["decision"]])
        # A run of another commit under the digest of the right one.
        forged = copy(RUN)
        forged["payload"]["source_commit"] = "f" * 40
        self.no(runs=[forged])

    def test_an_observation_of_another_commit(self) -> None:
        other = machine.seal(machine.emulator(source_commit="f" * 40))
        seen = isolation.observe(CONTROL, evidence=other["envelope"]["digest"])
        options = self.judged(seen)
        self.assertFalse(Verdict(**{**options, "runs": [other]}).accepts(seen))
        # A run that the observation does not name lends it no commit.
        lent = self.judged(self.seen, subject={"repository": OS, "commit": "f" * 40})
        self.assertFalse(Verdict(**{**lent, "runs": [other]}).accepts(self.seen))
        moved = self.judged(seen, subject={"repository": OS, "commit": "f" * 40})
        self.assertTrue(Verdict(**{**moved, "runs": [other]}).accepts(seen))

    def test_another_kind_of_environment(self) -> None:
        for environment in ("hosted", "physical"):
            self.assertFalse(Verdict(**self.judged(self.seen, environment=environment)).accepts(self.seen))
        # Its run was in an emulator, whatever the observation says.
        claimed = isolation.observe(CONTROL, environment="physical")
        for environment in ("emulated", "physical"):
            self.assertFalse(Verdict(**self.judged(claimed, environment=environment)).accepts(claimed))

    def test_another_repository(self) -> None:
        options = self.judged(self.seen, subject={"repository": native.CORE, "commit": COMMIT})
        self.assertFalse(Verdict(**options).accepts(self.seen))

    def test_a_record_that_is_only_a_result_of_a_tool(self) -> None:
        for record in (isolation.table(), classify(RUN, created_at=NOW)):
            self.assertFalse(Verdict(**self.judged(record)).accepts(record))

    def test_a_policy_that_was_not_the_one_used(self) -> None:
        options = self.judged(self.seen, domains=("software",))
        policy = copy(options["policy"])
        policy["payload"]["review_domains"] = ["kernel"]
        self.assertFalse(Verdict(**{**options, "policy": policy}).accepts(self.seen))
        self.assertFalse(Verdict(**{**options, "policy": reseal(policy)}).accepts(self.seen))

    def test_altered_records(self) -> None:
        decision = copy(self.good["decision"])
        decision["payload"]["scope"] = "other"
        self.no(decision=decision, scope="other")
        evidence = copy(self.good["evidence"])
        for item in evidence:
            item["payload"]["observed_at"] = NOW
        self.no(evidence=evidence)
        self.no({**self.seen, "payload": {**self.seen["payload"], "machine": "synthetic:elsewhere"}})

    def test_evidence_the_verdict_did_not_use(self) -> None:
        options = self.judged()
        self.assertFalse(Verdict(**{**options, "evidence": self.good["evidence"]}).accepts(self.seen))

    def test_a_revocation_ends_it(self) -> None:
        acceptance = Verdict(**self.good)
        self.assertTrue(acceptance.accepts(self.seen))
        self.good["verifier"].store.revoke(sha256(canonical(self.seen)))
        self.assertFalse(acceptance.accepts(self.seen))


if __name__ == "__main__":
    unittest.main()
