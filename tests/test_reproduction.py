import unittest

import toy_reproduction as toy
from support import ACTOR, NOW, ContractTest, copy, digest

from fzkml_common import seal, verify
from reproduction import compare, differences, missing, seal_delta

OUTPUT = "outputs"


def graded(protocol, runs, *manifests, at=NOW):  # type: ignore[no-untyped-def]
    report = compare(protocol, [toy.manifest(), *manifests], runs, at=at)
    return {item["question"]: item["status"] for item in report["findings"]}, report


def codes(report: dict) -> set[str]:
    return {item["code"] for item in report["problems"]}


class Manifests(ContractTest):
    def test_complete(self) -> None:
        self.assertEqual(missing(toy.manifest()), [])

    def test_every_silence_is_named(self) -> None:
        for field in ("flags", "target", "runtime", "image", "hardware", "randomness", "inputs", "command"):
            self.assertEqual(missing(toy.manifest(**{field: None})), [f"{field}_not_recorded"])
        # Stating that there is none is not silence.
        self.assertEqual(missing(toy.manifest(flags=[], randomness=[], inputs=[])), [])

    def test_seeds_splits_and_dependencies(self) -> None:
        def after(edit):  # type: ignore[no-untyped-def]
            item = copy(toy.manifest())
            edit(item)
            return missing(item)

        other = {"version": "1.2.3", "digest": digest("f")}
        second = {"repository": toy.REPOSITORY, "name": "synthetic-library", "locked": other, "observed": other}
        newer = {"version": "2.0.0", "digest": digest("f")}
        for edit, code in (
            (lambda m: m["randomness"][0].update(seed=None), "seed_missing"),
            (lambda m: m["inputs"][0].update(split=None), "split_not_recorded"),
            (lambda m: m["repositories"][0].update(clean=False), "source_not_clean"),
            (lambda m: m["repositories"][0].update(locks=[]), "lock_missing"),
            (lambda m: m["repositories"][0].update(toolchains=[]), "toolchain_not_pinned"),
            (lambda m: m["repositories"][0]["toolchains"][0].update(digest=None), "toolchain_not_pinned"),
            (lambda m: m["dependencies"][0].update(observed=None), "dependency_not_observed"),
            (lambda m: m["dependencies"][0].update(observed=newer), "dependency_differs_from_lock"),
            (lambda m: m["dependencies"].append(second), "dependency_versions_inconsistent"),
        ):
            self.assertEqual(after(edit), [code])

        def unobserved(item):  # type: ignore[no-untyped-def]
            item["dependencies"][0]["observed"] = None
            item["dependencies"].append({**second, "observed": None})

        self.assertEqual(after(unobserved), ["dependency_not_observed", "locked_content_depends_on_platform"])
        # Two versions of one package are normal.
        both = {**second, "locked": newer, "observed": newer}
        self.assertEqual(after(lambda m: m["dependencies"].append(both)), [])

    def test_differences(self) -> None:
        one, two = toy.manifest(), copy(toy.manifest())
        two["repositories"][0]["toolchains"][0]["version"] = "1.1"
        self.assertEqual(differences(one, two), ["toolchain"])
        self.assertEqual(differences(one, toy.other_target()), ["target"])
        self.assertEqual(differences(toy.manifest(flags=["a", "b"]), toy.manifest(flags=["b", "a"])), ["flags"])
        two = copy(one)
        two["repositories"][0]["commit"] = "c" * 40
        self.assertEqual(differences(one, two), ["source"])

    def test_contradictory_manifests(self) -> None:
        self.refused("duplicate_id", missing, toy.manifest(repositories=toy.manifest()["repositories"] * 2))
        self.refused("duplicate_id", missing, toy.manifest(randomness=[{"purpose": "a", "seed": 1}, {"purpose": "a", "seed": 2}]))
        item = copy(toy.manifest())
        item["dependencies"][0]["repository"] = "example.invalid/other"
        self.refused("unknown_repository", missing, item)


class Reruns(ContractTest):
    def test_equal_bytes(self) -> None:
        protocol = toy.protocol()
        status, report = graded(protocol, toy.runs(protocol))
        self.assertEqual(
            status,
            {"repeatability": "agrees", "second_operator": "agrees", "cross_target": "no_evidence",
             "scientific_replication": "not_assessed"},
        )
        self.assertEqual(report["problems"], [])

    def test_different_bytes(self) -> None:
        protocol = toy.protocol()
        runs = toy.runs(protocol)
        runs[2][OUTPUT][0]["digest"] = digest("b")  # Equal values do not make equal bytes.
        status, _ = graded(protocol, runs)
        self.assertEqual((status["repeatability"], status["second_operator"]), ("agrees", "disagrees"))
        runs = toy.runs(protocol)
        runs[2][OUTPUT][0]["values"] = [10, 21]  # One digest cannot stand for two results.
        self.assertEqual(graded(protocol, runs)[0]["second_operator"], "disagrees")

    def test_a_changed_compiler_or_target_starts_a_new_comparison(self) -> None:
        protocol = toy.protocol()
        compiler = copy(toy.manifest())
        compiler["repositories"][0]["toolchains"][0].update(version="1.1", digest=digest("c"))
        for changed in (compiler, toy.other_target()):
            status, report = graded(protocol, toy.runs(protocol, changed), changed)
            self.assertEqual((status["repeatability"], status["second_operator"]), ("agrees", "not_comparable"))
            self.assertIn("new_comparison_needed", codes(report))

    def test_crossing_targets_uses_the_registered_tolerance(self) -> None:
        protocol, there = toy.protocol(tolerance=(1, 2)), toy.other_target()
        for values, digit, result, status in (
            ([10, 20], "b", "equal_values", "agrees"),
            ([10, 21], "b", "different", "disagrees"),
            ([10], "b", "different", "disagrees"),
            (None, "b", "missing", "disagrees"),
        ):
            runs = toy.runs(protocol, there)
            runs[2][OUTPUT] = [{"name": "result", "digest": digest(digit), "values": values}]
            got, report = graded(protocol, runs, there)
            self.assertEqual(got["cross_target"], status)
            self.assertEqual(report["pairs"][-1][OUTPUT][0]["result"], result)
            self.assertEqual(got["second_operator"], "no_evidence")  # The target differs too.
        protocol = toy.protocol(tolerance=(1, 1))
        runs = toy.runs(protocol, there)
        runs[2][OUTPUT] = [{"name": "result", "digest": digest("b"), "values": [10, 21]}]
        got, report = graded(protocol, runs, there)
        self.assertEqual(got["cross_target"], "agrees")
        self.assertEqual(report["pairs"][-1][OUTPUT][0]["result"], "within_tolerance")
        # The tolerance does not excuse a difference on one target.
        runs[1][OUTPUT] = [{"name": "result", "digest": digest("b"), "values": [10, 21]}]
        self.assertEqual(graded(protocol, runs, there)[0]["repeatability"], "disagrees")

    def test_a_tolerance_chosen_afterwards(self) -> None:
        there = toy.other_target()
        protocol = toy.protocol(tolerance=(1, 1))
        late = copy(protocol)
        late["approval"]["at"] = "2030-01-01T12:30:00Z"  # After the runs had started.
        status, report = graded(late, toy.runs(late, there), there)
        self.assertEqual(status["cross_target"], "no_evidence")
        self.assertIn("rule_fixed_after_start", codes(report))
        # Runs recorded under the old rule do not count under a wider one.
        wider = toy.protocol(tolerance=(5, 1))
        status, report = graded(wider, toy.runs(protocol, there), there)
        self.assertEqual(status["cross_target"], "no_evidence")
        self.assertIn("protocol_changed", codes(report))
        status, report = graded(unapproved := toy.protocol(approval=None), toy.runs(unapproved))
        self.assertEqual(status["repeatability"], "incomplete")
        self.assertIn("rule_not_approved", codes(report))

    def test_an_incomplete_environment_qualifies_nothing(self) -> None:
        bad = copy(toy.manifest())
        bad["randomness"][0]["seed"] = None
        extra = copy(toy.manifest())
        pin = {"version": "9", "digest": digest("d")}
        extra["dependencies"].append({"repository": toy.REPOSITORY, "name": "surprise", "locked": pin, "observed": pin})
        for manifest, code in ((bad, "seed_missing"), (extra, "unapproved_dependency")):
            protocol = toy.protocol(manifest)
            runs = [toy.run(protocol, slot, manifest) for slot in ("clean-1", "clean-2", "rerun")]
            status, report = graded(protocol, runs, manifest)
            self.assertEqual(set(status.values()), {"no_evidence", "not_assessed"})
            self.assertIn(code, codes(report))

    def test_the_second_operator_is_somebody_else_and_blind(self) -> None:
        protocol = toy.protocol()
        for change, code in (
            ({"operator": "synthetic:first"}, "same_operator"),
            ({"received": ["build_artifacts"]}, "second_operator_not_blinded"),
            ({"received": ["expected_outputs"]}, "second_operator_not_blinded"),
            ({"clean_start": False}, "not_a_clean_start"),
            ({"operator": "synthetic:approver"}, "operator_approved_own_rule"),
            ({"attempt": 2}, "too_many_attempts"),
            ({"manifest": digest("0")}, "manifest_missing"),
            ({"finished_at": "2031-01-01T00:00:00Z"}, "run_in_the_future"),
        ):
            with self.subTest(code=code):
                status, report = graded(protocol, toy.runs(protocol, **change))
                self.assertEqual(status["second_operator"], "no_evidence")
                self.assertIn(code, codes(report))
                self.assertEqual(status["repeatability"], "incomplete")

    def test_the_first_operator_uses_the_registered_environment(self) -> None:
        there = toy.other_target()
        for protocol in (toy.protocol(), toy.protocol(tolerance=(1, 1))):
            runs = [toy.run(protocol, slot, there) for slot in ("clean-1", "clean-2", "rerun")]
            status, report = graded(protocol, runs, there)
            self.assertEqual(set(status.values()), {"no_evidence", "not_assessed"})
            self.assertIn("not_the_registered_environment", codes(report))

    def test_the_remaining_refusals(self) -> None:
        protocol = toy.protocol()
        runs = toy.runs(protocol)
        runs[1]["operator"] = "synthetic:third"
        status, report = graded(protocol, runs)
        self.assertIn("first_operator_not_one_person", codes(report))
        self.assertEqual(status["second_operator"], "incomplete")
        early, small = copy(protocol), copy(protocol)
        early["approval"]["at"] = "2029-01-01T00:00:00Z"
        small["plan"].pop(0)
        self.assertIn("approval_precedes_protocol", codes(graded(early, [])[1]))
        self.assertIn("plan_too_small", codes(graded(small, [])[1]))
        self.refused("unknown_manifest", graded, toy.protocol(toy.other_target()), [])

    def test_failures_and_missing_runs_stay_visible(self) -> None:
        protocol = toy.protocol()
        good = toy.runs(protocol)
        self.assertIn("planned_run_missing", codes(graded(protocol, good[:2])[1]))
        retried = [toy.failed(protocol, "clean-1"), {**good[0], "attempt": 2}, *good[1:]]
        status, report = graded(protocol, retried)
        self.assertEqual(status["repeatability"], "agrees")  # One planned retry, disclosed.
        self.assertEqual(codes(report), {"run_not_completed"})
        self.assertEqual((report["attempts"][0]["completed"], report["attempts"][0]["failed"]), (1, 1))
        status, report = graded(protocol, retried[1:])
        self.assertEqual(status["repeatability"], "incomplete")
        self.assertIn("attempt_omitted", codes(report))
        status, report = graded(protocol, [good[0], good[1], toy.failed(protocol, "rerun")])
        self.assertIn("planned_run_never_completed", codes(report))
        self.assertIn("repeated_after_success", codes(graded(protocol, [*good, {**good[0], "attempt": 2}])[1]))

    def test_expected_output(self) -> None:
        protocol = toy.protocol()
        protocol[OUTPUT][0]["expected"] = digest("b")
        self.assertIn("expected_output_differs", codes(graded(protocol, toy.runs(protocol))[1]))

    def test_expiry_and_preservation(self) -> None:
        protocol = toy.protocol()
        status, _ = graded(protocol, toy.runs(protocol), at="2030-07-01T00:00:00Z")
        self.assertEqual(status["repeatability"], "expired")
        short, partial = copy(protocol), copy(protocol)
        short["preservation"][0]["keep_until"] = "2030-06-01T00:00:00Z"
        partial["preservation"].pop()
        for item, code in ((short, "preservation_ends_before_expiry"), (partial, "preservation_incomplete")):
            status, report = graded(item, toy.runs(item))
            self.assertEqual(status["repeatability"], "incomplete")
            self.assertIn(code, codes(report))

    def test_impossible_protocols_and_runs(self) -> None:
        protocol = toy.protocol()
        for changes, code in (
            ({"allowed_differences": ["target"]}, "question_mismatch"),
            ({"question": "semantic_equivalence", "allowed_differences": ["source"]}, "question_mismatch"),
            ({"question": "semantic_equivalence", "allowed_differences": ["randomness"]}, "question_mismatch"),
            ({"expires_at": "2029-01-01T00:00:00Z"}, "invalid_expiry"),
            ({"question": "scientific_replication"}, "schema_violation"),
        ):
            self.refused(code, graded, {**protocol, **changes}, [])
        loose = copy(protocol)
        loose[OUTPUT][0]["tolerance"] = {"numerator": 1, "denominator": 1}
        self.refused("tolerance_mismatch", graded, loose, [])
        for change, code in (
            ({"slot": "extra"}, "unknown_slot"),
            ({"finished_at": "2029-01-01T00:00:00Z"}, "invalid_interval"),
            ({"failure": "hidden"}, "failure_mismatch"),
        ):
            self.refused(code, graded, protocol, [toy.run(protocol, "clean-1") | change])
        for item in (None, {}, [], "run"):
            self.refused("schema_violation", graded, protocol, [item])
            self.refused("schema_violation", graded, protocol, [], item)
            self.refused("schema_violation", graded, item, [])
        self.refused("duplicate_attempt", graded, protocol, [toy.run(protocol, "clean-1")] * 2)


class Sealing(ContractTest):
    def test_outcomes(self) -> None:
        def record(kind, payload):  # type: ignore[no-untyped-def]
            return seal(
                kind=f"environment.{kind}", subject_id="synthetic:environment", payload=payload,
                purpose="synthetic_test", actor=ACTOR, policy_epoch=0, created_at=NOW,
            )

        protocol = toy.protocol()
        good, bad = toy.runs(protocol), toy.runs(protocol)
        bad[1][OUTPUT][0]["digest"] = digest("b")
        manifests = [record("manifest", toy.manifest())]
        for runs, outcome in ((good, "NO_DECISION"), (bad, "FAIL")):
            sealed = seal_delta(
                record("protocol", protocol), manifests, [record("run", item) for item in runs],
                actor=ACTOR, created_at=NOW,
            )
            verify(sealed)
            self.assertEqual(sealed["envelope"]["decision"]["outcome"], outcome)
        altered = record("run", good[0])
        altered["payload"]["outputs"] = []
        self.refused("digest_mismatch", seal_delta, record("protocol", protocol), manifests, [altered], actor=ACTOR, created_at=NOW)
        self.refused("wrong_kind", seal_delta, manifests[0], manifests, [], actor=ACTOR, created_at=NOW)


if __name__ == "__main__":
    unittest.main()
