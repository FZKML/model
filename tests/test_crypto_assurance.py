"""Synthetic cryptographic policy, custody and typed-statement assurance."""

from copy import deepcopy
from dataclasses import replace

from domain_reasoning import preflight, reason
from domain_reasoning.crypto_assurance import Desk, assess, key_event, migration, reasoning_inputs
from domain_reasoning.crypto_assurance.assurance import VECTOR, digest
from domain_reasoning.crypto_assurance.synthetic import (
    EPOCH, HARNESS, NOW, SHA_256_ABC, UNTIL, changed, changed_vector, evaluate, fixture, pin, profile, record,
)
from fzkml_common import ContractError, canonical, load, verify
from support import ContractTest

NEXT = "2030-01-05T00:00:00Z"


def options(operation):
    return {"handle": operation["payload"]["key_handle"], "profile": operation["payload"]["profile"],
            "role": "encryption", "actor": "synthetic:custodian", "expires_at": UNTIL}


def append(desk, event, now=NEXT):
    return replace(desk, records={**desk.records, digest(event): event},
                   key_heads={**desk.key_heads, event["payload"]["handle"]: digest(event)}, now=now)


class OperationPolicy(ContractTest):
    def assert_result(self, wanted, code, operation, desk):
        report = assess(operation, desk)
        self.assertEqual((report["payload"]["result"], report["payload"]["reason"]), (wanted, code))
        self.assertEqual(report["payload"]["authority"], "NONE")
        self.assertEqual(report["payload"]["independent_acceptance"], "NOT_OBTAINED")
        self.assertEqual(report["envelope"]["decision"]["outcome"], "FAIL" if wanted == "denied" else "NO_DECISION")
        return report

    def test_all_sixty_three_cases_match_the_independent_fixture_expectations(self):
        report = evaluate()
        self.assertEqual((report["cases"], report["correct"]), (63, 63))
        self.assertEqual(report["totals"], {"eligible_fixture": 9, "denied": 36, "unknown": 18})

    def test_authenticated_and_legacy_contexts_are_explicit(self):
        for name, auth in (("aes_256_gcm", "none"), ("aes_256_ctr", "native_aead")):
            with self.subTest(name=name):
                operation, desk = fixture(name)
                self.assert_result("denied", "crypto_authentication_required", changed(operation, authentication=auth), desk)
        operation, desk = fixture("aes_256_ctr")
        self.assert_result("denied", "crypto_action_forbidden", changed(operation, action="seal_payload"), desk)

    def test_keyless_operations_refuse_opaque_keys_too(self):
        operation, desk = fixture("sha_256")
        token = "synthetic:key:" + "1" * 64
        self.assert_result("denied", "crypto_unexpected_key", changed(operation, key_handle=token), desk)
        self.assert_result("denied", "crypto_unexpected_key", changed(operation, key_head=pin("unknown")), desk)

    def test_exact_library_and_threat_context_attestation(self):
        operation, desk = fixture("aes_256_gcm")
        implementation = {**operation["payload"]["implementation"], "build": pin("other")}
        for mutation in ({"implementation": implementation}, {"assumptions": ["trusted_expected_digest"]},
                         {"standard": "sp800_38a_2001"}):
            self.assert_result("denied", "crypto_operation_policy_mismatch", changed(operation, **mutation), desk)
        reported, current = changed_vector(operation, desk, implementation=implementation)
        self.assert_result("unknown", "crypto_vector_scope", reported, current)

    def test_public_known_answer_replays_exact_value_and_does_not_make_a_security_claim(self):
        operation, desk = fixture("sha_256")
        vector = desk.records[operation["payload"]["vector"]]
        self.assertEqual(vector["payload"]["expected"], SHA_256_ABC)
        self.assertEqual(vector["payload"]["source"], "rfc6234-sha256-abc")
        report = self.assert_result("eligible_fixture", "crypto_named_fixture_matches", operation, desk)
        self.assertEqual(load(canonical(report)), verify(report))
        self.assertEqual(report["payload"]["vector_state"], "match")
        self.assertNotIn(SHA_256_ABC.encode(), canonical(report))

    def test_wrong_input_scope_or_public_reference_is_unknown(self):
        operation, desk = fixture("sha_256")
        self.assert_result("unknown", "crypto_vector_scope", changed(operation, input=pin("another input")), desk)
        swapped, current = changed_vector(operation, desk, case="synthetic:different-pattern")
        self.assert_result("unknown", "crypto_vector_scope", swapped, current)
        for mutation in ({"source": "synthetic:unapproved-reference"}, {"expected": pin("replacement answer")}):
            vector, live = changed_vector(operation, desk, **mutation)
            self.assert_result("unknown", "crypto_vector_reference_mismatch", vector, live)
        self.assert_result("unknown", "crypto_vector_unregistered", operation, replace(desk, answers={}))

    def test_a_valid_envelope_is_not_live_evidence(self):
        operation, desk = fixture("sha_256")
        self.assert_result("unknown", "crypto_evidence_expired", operation, replace(desk, now=UNTIL))
        self.assert_result("unknown", "crypto_policy_stale", operation, replace(desk, epoch=EPOCH + 1))
        self.assert_result("unknown", "crypto_evidence_from_future", operation, replace(desk, now="2030-01-03T00:00:00Z"))
        vector = operation["payload"]["vector"]
        self.assert_result("denied", "crypto_input_revoked", operation, replace(desk, is_revoked=lambda key: key == vector))
        old = desk.records[vector]
        payload = {**old["payload"], "observed": pin("different value")}
        altered = record(VECTOR, payload["case"], payload, HARNESS, NOW)
        self.assert_result("unknown", "crypto_evidence_pin_mismatch", operation,
                           replace(desk, records={**desk.records, vector: altered}))

    def test_vector_cannot_be_supplied_by_the_operation_proposer(self):
        operation, desk = fixture("sha_256")
        old = desk.records[operation["payload"]["vector"]]
        vector = record(VECTOR, old["payload"]["case"], old["payload"], operation["envelope"]["actor"], NOW)
        self.assert_result("unknown", "crypto_untrusted_producer", changed(operation, vector=digest(vector)),
                           replace(desk, records={**desk.records, digest(vector): vector}))

    def test_redaction_rejects_key_material_and_does_not_repeat_it(self):
        operation, desk = fixture("aes_256_gcm")
        canary = "synthetic-secret-material-canary"
        for fields in ({"key": canary}, {"key_handle": canary}):
            with self.assertRaises(ContractError) as found:
                changed(operation, **fields)
            self.assertNotIn(canary, str(found.exception))
        report = assess(operation, desk)
        self.assertNotIn(b'"key_handle":', canonical(report))
        self.assertNotIn(b'"observed":', canonical(report))

    def test_post_quantum_migration_requires_matching_contract_and_remains_research(self):
        before, after, wrong = (profile(name) for name in ("ed25519", "ml_dsa_65", "ml_kem_768"))
        operations = {digest(item): item for item in (before, after, wrong)}
        desk = Desk(operations, frozenset(operations), {}, {}, NOW, EPOCH)
        report = migration(digest(before), digest(after), desk)
        self.assertEqual(report["payload"]["status"], "research_candidate")
        self.assertEqual(report["payload"]["activation"], "NOT_OBTAINED")
        self.assertEqual(report["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(migration(digest(before), digest(wrong), desk)["payload"]["status"], "incomparable")
        stale = replace(desk, approved_profiles={digest(before)})
        self.assertEqual(migration(digest(before), digest(after), stale)["payload"]["status"], "insufficient_evidence")


class Lifecycle(ContractTest):
    def setUp(self):
        self.op, self.desk = fixture("aes_256_gcm")
        self.old = self.desk.records[self.op["payload"]["key_head"]]
        self.params = options(self.op)

    def reject_transition(self, code, desk, **parameters):
        self.refused(code, lambda: key_event(desk, **parameters))

    def test_generation_is_not_storage_and_custody_is_separated(self):
        new = {**self.params, "handle": "synthetic:key:" + "3" * 64}
        born = key_event(self.desk, **new, action="generate")
        state = append(self.desk, born)
        self.reject_transition("crypto_key_custody", state, **new, action="store", previous=born)
        unready = changed(self.op, key_handle=born["payload"]["handle"], key_head=digest(born))
        self.assertEqual(assess(unready, state)["payload"]["reason"], "crypto_key_inactive")
        stored = key_event(state, **{**new, "actor": "synthetic:other"}, action="store", previous=born)
        ready = changed(unready, key_head=digest(stored))
        self.assertEqual(assess(ready, append(state, stored))["payload"]["result"], "eligible_fixture")

    def test_rotation_pins_successor_and_retires_old_handle(self):
        replacement = "synthetic:key:" + pin("replacement")[7:]
        new = {**self.params, "handle": replacement, "replaces": self.params["handle"]}
        born = key_event(self.desk, **new, action="generate")
        state = append(self.desk, born)
        self.reject_transition("crypto_key_rotation", state, **self.params, action="rotate",
                     previous=self.old, replacement=replacement)
        stored = key_event(state, **{**new, "actor": "synthetic:other"}, action="store", previous=born)
        state = append(state, stored, "2030-01-06T00:00:00Z")
        retired = key_event(state, **self.params, action="rotate", previous=self.old, replacement=replacement)
        state = append(state, retired, "2030-01-06T00:00:00Z")
        old = changed(self.op, key_head=digest(retired))
        self.assertEqual(assess(old, state)["payload"]["reason"], "crypto_key_inactive")
        fresh = changed(self.op, key_handle=replacement, key_head=digest(stored))
        self.assertEqual(assess(fresh, state)["payload"]["result"], "eligible_fixture")
        self.assertEqual(assess(self.op, state)["payload"]["reason"], "crypto_key_head_stale")

    def test_compromise_deny_and_destroy_no_resurrection(self):
        state = replace(self.desk, now=NEXT)
        compromised = key_event(state, **self.params, action="compromise", previous=self.old)
        state = append(state, compromised, "2030-01-06T00:00:00Z")
        self.reject_transition("crypto_key_transition", state, **self.params, action="store", previous=compromised)
        changed_op = changed(self.op, key_head=digest(compromised))
        self.assertEqual(assess(changed_op, state)["payload"]["reason"], "crypto_key_inactive")
        destroyed = key_event(state, **self.params, action="destroy", previous=compromised)
        self.assertIsNone(destroyed["payload"]["custodian"])
        self.assertEqual(destroyed["payload"]["state"], "destroyed")
        self.assertEqual(assess(changed(changed_op, key_head=digest(destroyed)),
                                append(state, destroyed, "2030-01-07T00:00:00Z"))["payload"]["reason"], "crypto_key_inactive")
        self.reject_transition("crypto_key_transition", replace(self.desk, now=NEXT), **self.params, action="destroy", previous=self.old)

    def test_revocation_counts_even_without_a_new_evidence_record(self):
        revoked = replace(self.desk, is_revoked=lambda key: key == self.params["handle"])
        self.assertEqual(assess(self.op, revoked)["payload"]["reason"], "crypto_key_revoked")
        at = replace(self.desk, now=NEXT)
        denied = key_event(at, **self.params, action="revoke", previous=self.old)
        stale = assess(self.op, append(at, denied))
        self.assertEqual(stale["payload"]["reason"], "crypto_key_head_stale")
        current = changed(self.op, key_head=digest(denied))
        self.assertEqual(assess(current, append(at, denied))["payload"]["result"], "denied")

    def test_bad_lineage_or_key_role_are_refused(self):
        head = self.op["payload"]["key_head"]
        self.reject_transition("crypto_key_head_stale", replace(self.desk, key_heads={}), **self.params,
                     action="revoke", previous=self.old)
        self.reject_transition("crypto_key_history_link", replace(self.desk, now=NEXT),
                     **{**self.params, "expires_at": "2030-01-20T00:00:00Z"}, action="revoke", previous=self.old)
        self.assertEqual(assess(changed(self.op, key_head=None), self.desk)["payload"]["reason"], "crypto_key_evidence_missing")
        self.assertEqual(assess(changed(self.op, key_head=pin("another head")), self.desk)["payload"]["reason"],
                         "crypto_key_head_stale")
        timeline = deepcopy(self.old)
        timeline["payload"]["role"] = "signing"
        self.refused("digest_mismatch", verify, timeline)
        wrong_op, other = fixture("ed25519")
        desk = replace(self.desk, records={**other.records, **self.desk.records},
                       key_heads={**other.key_heads, **self.desk.key_heads})
        misuse = changed(self.op, key_handle=wrong_op["payload"]["key_handle"], key_head=wrong_op["payload"]["key_head"])
        self.assertEqual(assess(misuse, desk)["payload"]["reason"], "crypto_key_purpose_mismatch")
        self.assertIn(head, desk.records)


class Statements(ContractTest):
    def test_only_the_named_conformance_statement_is_supported(self):
        operation, desk = fixture("sha_256")
        handoff = reasoning_inputs(operation, desk, live=lambda: desk)
        self.assertEqual(preflight(handoff.proposal, handoff.desk), [])
        result = reason(handoff.proposal, handoff.desk)
        self.assertEqual(result["payload"]["claim"]["standing"], "supported_in_scope")
        self.assertEqual(result["payload"]["assumptions"], [{"code": "trusted_expected_digest", "source": "checker"}])
        self.assertEqual(result["payload"]["independent_review"], "NOT_OBTAINED")
        scope = next(row["scope"] for row in handoff.graph["payload"]["nodes"] if row["kind"] == "proposition")
        self.assertEqual((scope["property"], scope["quantifier"], scope["predicate"]), ("conformance", "cases", "named_vector_agrees"))
        stronger = reasoning_inputs(operation, desk, live=lambda: desk, claim="protocol_secure")
        self.assertEqual(reason(stronger.proposal, stronger.desk)["payload"]["claim"]["standing"], "never_supported")

    def test_a_current_mismatch_refutes_and_a_withdrawal_stops_the_binding(self):
        operation, live = fixture("aes_256_gcm")
        mismatch, other = changed_vector(operation, live, observed=pin("wrong recorded answer"))
        bad = reasoning_inputs(mismatch, other, live=lambda: other)
        self.assertEqual(reason(bad.proposal, bad.desk)["payload"]["claim"]["standing"], "contradicted")
        handoff = reasoning_inputs(operation, live, live=lambda: live)
        live = replace(live, key_heads={})
        self.assertEqual(preflight(handoff.proposal, handoff.desk), ["evidence_withdrawn"])
        self.refused("proposal_refused", reason, handoff.proposal, handoff.desk)

    def test_no_graph_for_invalid_policy_or_missing_vector(self):
        operation, desk = fixture("sha_256")
        for changed_op in (changed(operation, vector=None), changed(operation, purpose="protected_payload")):
            self.refused("crypto_named_observation_missing", reasoning_inputs, changed_op, desk, live=lambda: desk)
