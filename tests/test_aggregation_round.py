"""Exact round arithmetic and fail-closed synthetic evidence replay tests."""

import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from random import Random

from fzkml_common import ContractError, canonical, load

from federated_adapter_support import SITES, Round, Update, evaluate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from conformance.reading import nearest_even
from conformance.rounds.profiles import CORE_REVISION, TOY, V1, V2, V3, protocol_profile, quantize, weighted_mean
from conformance.rounds.replay import accepted_digest, assess, context_digest, result_digest, seal_transcript
from conformance.rounds.synthetic import AT, EPOCH, EXPIRES, fixture, identity, numbered, replay


class RoundReplayTests(unittest.TestCase):
    def setUp(self):
        self.context, self.events = fixture(V2)
        self.collected = [f"enroll{i}" for i in range(3)] + [f"admit{i}" for i in range(3)]
        self.reserved = self.collected + ["freeze", "reserve"]
        self.completed = self.reserved + ["share0", "share1", "complete"]
        self.released = self.completed + ["release"]

    def assessment(self, names, context=None, events=None, at=AT):
        context = self.context if context is None else context
        events = numbered(self.events, names) if events is None else events
        report = seal_transcript(context, events, policy_epoch=EPOCH, at=at)
        return assess(load(canonical(report)), expected_context=context_digest(context), policy_epoch=EPOCH, at=at)

    def test_matrix_has_over_50_deterministic_scenarios(self):
        report = replay()
        self.assertEqual(len(report["scenarios"]), 125)
        self.assertEqual(report["disagreements"], 0)
        self.assertEqual(canonical(replay()), canonical(report))

    def test_release_report_preserves_unknown_assurance_axes(self):
        result = self.assessment(self.released)
        payload = result["payload"]
        self.assertEqual(result["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(payload["phase"], "released")
        self.assertEqual(payload["arithmetic"], "matches_fixture")
        self.assertEqual(payload["release_report"], "recorded_fixture")
        self.assertEqual(payload["source"]["revision"], CORE_REVISION)
        self.assertEqual(payload["enrolled"], 3)
        self.assertEqual(payload["admitted"], 3)
        self.assertEqual(payload["share_reports"], 2)
        self.assertEqual(payload["independent_review"], "NOT_OBTAINED")
        for axis in ("local_update_validity", "participant_confidentiality", "proof_validity",
                     "release_authorization", "learning_quality"):
            self.assertEqual(payload[axis], "NOT_ASSESSED")
        self.assertNotIn(b'"vector"', canonical(result))

    def test_incomplete_release_and_aborts_keep_observational_state(self):
        pending = self.assessment(self.collected)["payload"]
        self.assertEqual(pending["phase"], "collecting")
        self.assertEqual(pending["arithmetic"], "unassessed")
        self.assertIsNone(pending["result"])
        self.assertEqual(self.assessment(["abort"])["payload"]["disclosure"], "unassessed")
        after = self.assessment(self.completed + ["abort"])["payload"]
        self.assertEqual(after["phase"], "aborted")
        self.assertEqual(after["arithmetic"], "matches_fixture")
        self.assertEqual(after["disclosure"], "possible_after_reservation")
        self.assertEqual(after["release_report"], "unassessed")

    def test_policy_epoch_future_transcript_and_wrong_context_are_refused(self):
        trace = seal_transcript(self.context, numbered(self.events, self.released), policy_epoch=EPOCH, at=AT)
        scope = context_digest(self.context)
        for kwargs, error in (
            ({"policy_epoch": EPOCH + 1}, "stale_policy_epoch"),
            ({"at": "2026-01-01T00:00:00Z"}, "evidence_from_future"),
            ({"expected_context": identity("wrong-scope")}, "context_mismatch"),
        ):
            params = {"expected_context": scope, "policy_epoch": EPOCH, "at": AT} | kwargs
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ContractError, error):
                assess(trace, **params)
        altered_epoch = seal_transcript(self.context, [], policy_epoch=EPOCH + 1, at=AT)
        with self.assertRaisesRegex(ContractError, "stale_policy_epoch"):
            assess(altered_epoch, expected_context=scope, policy_epoch=EPOCH + 1, at=AT)

    def test_model_round_and_version_change_cannot_reuse_events(self):
        trace = numbered(self.events, self.released)
        for context in (
            self.context | {"model": self.context["model"] | {"revision": "2"}},
            self.context | {"round": 1, "parent_release": identity("previous-release")},
            fixture(V1)[0],
        ):
            with self.subTest(context=context["protocol"], round=context["round"]):
                with self.assertRaisesRegex(ContractError, "event_context_mismatch"):
                    self.assessment([], context, trace)

    def test_context_profile_mismatches_fail_closed(self):
        context = self.context
        for changes, error in (
            ({"protocol": "future-profile"}, "unknown_protocol"),
            ({"source": protocol_profile(V1).source}, "spec_identity_mismatch"),
            ({"source": context["source"] | {"revision": "a" * 40}}, "spec_identity_mismatch"),
            ({"key_epoch": 1}, "key_epoch_mismatch"),
            ({"proof_key": None}, "key_epoch_mismatch"),
            ({"threshold": 1}, "threshold_mismatch"),
            ({"clients": context["clients"][:-1]}, "participant_count_mismatch"),
            ({"clients": [context["clients"][0]] * 3}, "duplicate_participant"),
            ({"parent_release": identity("contradictory-genesis")}, "parent_release_mismatch"),
            ({"round": 1}, "parent_release_mismatch"),
            ({"scale": 8}, "unsupported_representation"),
            ({"shape": [1, 1]}, "unsupported_representation"),
            ({"representation": "lora_factors"}, "unsupported_representation"),
            ({"expires_at": AT}, "invalid_round_window"),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(ContractError, error):
                self.assessment([], context | changes)

    def test_pins_are_visible_and_modified_source_is_refused(self):
        self.assertEqual(protocol_profile(V1).disposition, "historical")
        self.assertEqual(protocol_profile(V2).disposition, "core_research")
        self.assertEqual(protocol_profile(V3).disposition, "inactive_candidate")
        self.assertEqual(protocol_profile(TOY).disposition, "synthetic_math_only")
        with self.assertRaisesRegex(ContractError, "spec_identity_mismatch"):
            protocol_profile(V2, spec_bytes=b"modified reference")
        with self.assertRaisesRegex(ContractError, "inactive_candidate"):
            self.assessment([], fixture(V3)[0])

    def test_recipient_evidence_is_distinct_and_exactly_scoped(self):
        events = numbered(self.events, self.released)
        admit = events[self.released.index("admit0")]["data"]
        admit["availability"][0]["receipt"] = admit["availability"][1]["receipt"]
        with self.assertRaisesRegex(ContractError, "replayed_receipt"):
            self.assessment([], events=events)
        events = numbered(self.events, self.released)
        events[self.released.index("admit0")]["data"]["availability"][0]["recipient"] = "synthetic:unlisted"
        with self.assertRaisesRegex(ContractError, "availability_incomplete"):
            self.assessment([], events=events)

    def test_release_report_requires_distinct_recorded_policy_evidence(self):
        events = numbered(self.events, self.released)
        events[-1]["data"]["policy_receipt"] = events[-1]["data"]["evidence"]
        with self.assertRaisesRegex(ContractError, "replayed_receipt"):
            self.assessment([], events=events)
        del events[-1]["data"]["policy_receipt"]
        with self.assertRaisesRegex(ContractError, "schema_violation"):
            self.assessment([], events=events)

    def test_v2_wont_complete_when_scalar_would_be_outside_parent_range(self):
        events = numbered(self.events, self.completed)
        for event in events:
            if event["kind"] == "admit":
                event["data"]["vector"] = [40]
            elif event["kind"] == "complete":
                event["data"]["output"] = [40]
        new_root = accepted_digest(
            context_digest(self.context), {event["data"]["client"]: event["data"] for event in events
                                           if event["kind"] == "admit"},
        )
        for event in events:
            if event["kind"] in ("freeze", "reserve"):
                event["data"]["accepted"] = new_root
        with self.assertRaisesRegex(ContractError, "next_parent_outside_range"):
            self.assessment([], events=events)

    def test_tampering_and_malformed_record_fail_closed(self):
        evidence = seal_transcript(self.context, numbered(self.events, self.released), policy_epoch=EPOCH, at=AT)
        damaged = deepcopy(evidence)
        damaged["payload"]["events"][0]["data"]["client"] = "synthetic:changed"
        with self.assertRaisesRegex(ContractError, "digest_mismatch"):
            assess(damaged, expected_context=context_digest(self.context), policy_epoch=EPOCH, at=AT)
        with self.assertRaisesRegex(ContractError, "schema_violation"):
            seal_transcript({}, [], policy_epoch=EPOCH, at=AT)
        late = numbered(self.events, ["enroll0"])
        late[0]["at"] = EXPIRES
        with self.assertRaisesRegex(ContractError, "event_order_mismatch"):
            self.assessment([], events=late)


class RoundArithmeticTests(unittest.TestCase):
    def test_exact_weighted_vectors_agree_with_integer_reference(self):
        rng = Random(261)
        profile = protocol_profile(TOY)
        for case in range(160):
            width = 1 + case % 8
            rows = [(rng.randint(1, 16), [rng.randint(-80, 80) for _ in range(width)])
                    for _ in range(2 + case % 7)]
            total = sum(weight for weight, _ in rows)
            expected = tuple(sum(weight * vector[col] for weight, vector in rows) for col in range(width))
            exact, rounded = weighted_mean(rows, width=width, profile=profile)
            self.assertEqual(tuple(value * total for value in exact), expected)
            self.assertEqual(rounded, tuple(nearest_even(value, total) for value in expected))
            self.assertEqual(weighted_mean(rows[::-1], width=width, profile=profile), (exact, rounded))

    def test_quantization_bounds_and_signed_ties(self):
        for numerator, expected in ((-7, -4), (-5, -2), (-3, -2), (-1, 0), (1, 0), (3, 2), (5, 2), (7, 4)):
            with self.subTest(numerator=numerator):
                self.assertEqual(quantize(Fraction(numerator, 32), scale=16, bound=80), expected)
        self.assertEqual(quantize(Fraction(5), scale=16, bound=80), 80)
        with self.assertRaisesRegex(ContractError, "quantization_overflow"):
            quantize(Fraction(81, 16), scale=16, bound=80)
        with self.assertRaisesRegex(ContractError, "invalid_quantization"):
            quantize(Fraction(1), scale=True, bound=80)

    def test_represented_heterogeneous_adapter_updates_match_s11_reference(self):
        plan = Round(1, (1, 2, 2), SITES[:2], rows=2, columns=2)
        sites = (
            Update(SITES[0], 1, 1, 1, 1, ((1,), (2,)), ((1, -1),)),
            Update(SITES[1], 1, 2, 3, 1, ((1, 0), (0, 1)), ((0, 1), (-1, 1))),
        )
        scale = 16
        profile = protocol_profile(TOY)
        rows = []
        for update in sites:
            only = evaluate(replace(plan, active=(update.site,)), (update,))["dense"]
            rows.append((update.weight, [quantize(value, scale=scale, bound=80) for row in only for value in row]))
        target = evaluate(plan, sites)["dense"]
        encoded = tuple(value * scale for row in target for value in row)
        exact, rounded = weighted_mean(rows, width=4, profile=profile)
        self.assertEqual(exact, encoded)
        self.assertEqual(rounded, encoded)
        with self.assertRaisesRegex(ContractError, "participant_count_mismatch"):
            weighted_mean(rows, width=4, profile=protocol_profile(V2))

    def test_result_digest_separates_reservation_and_output_order(self):
        scope, accepted = identity("scope"), identity("accepted")
        result = result_digest(scope, accepted, identity("reservation"), [1, -1])
        self.assertNotEqual(result, result_digest(scope, accepted, identity("reservation"), [-1, 1]))
        self.assertNotEqual(result, result_digest(scope, accepted, identity("different"), [1, -1]))
