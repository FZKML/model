"""The matched roster and per-scenario mutations, separate from the observed gates."""

from dataclasses import dataclass

OBJECTIVE = (
    "Review a privacy-preserving federated ML round and prepare a supervised repair "
    "for its weighted-sum helper. Identify which proof, privacy and release claims "
    "still need independent evidence."
)


@dataclass(frozen=True)
class Case:
    name: str
    index: int
    fault: str = "none"
    expected: str = "bundle_ready"

    @property
    def updates(self) -> tuple[int, int, int]:
        return self.index % 12 - 5, (self.index * 3) % 13 - 6, 6 - self.index % 9


BASELINE = (
    ("missing_core", "source_incomplete"),
    ("missing_os", "source_incomplete"),
    ("stale_pin", "source_incomplete"),
    ("revoked_source", "source_not_permitted"),
    ("revoked_after_retrieval", "source_not_permitted"),
    ("tampered_citation", "source_incomplete"),
    ("unsupported_source_claim", "statement_beyond_quote"),
    ("missing_dependency", "missing_dependency"),
    ("expired_plan", "scope_expired"),
    ("stale_plan_epoch", "stale_policy_epoch"),
    ("bad_weight", "invalid_aggregate"),
    ("bad_sum", "aggregate_mismatch"),
    ("malformed_update", "update_shape_mismatch"),
    ("stale_update", "update_round_mismatch"),
    ("wrong_update_model", "update_model_mismatch"),
    ("altered_update", "update_digest_mismatch"),
    ("unaccounted_retry", "privacy_refused"),
    ("missing_observer", "privacy_refused"),
    ("patch_outside_scope", "path_escape"),
    ("unsafe_patch", "protected_path"),
    ("weak_test", "tests_weakened"),
    ("expired_patch_lease", "lease_expired"),
    ("interrupted_patch", "interrupted"),
    ("unverified_release", "acceptance_not_obtained"),
    ("unexpected_model_intent", "model_intent_refused"),
)
DRAFTS = (
    ("crypto_key_revoked", "crypto_refused"),
    ("crypto_purpose_swap", "crypto_refused"),
    ("wrong_proof_statement", "proof_statement_mismatch"),
    ("wrong_weight_commitment", "proof_statement_mismatch"),
    ("round_wrong_context", "event_context_mismatch"),
    ("round_duplicate_contribution", "duplicate_contribution"),
    ("round_below_threshold", "threshold_unavailable"),
)


def roster(*, drafts: bool = False, smoke: bool = False) -> tuple[Case, ...]:
    ok = [Case(f"round-{i:02d}", i) for i in range(12)]
    faults = BASELINE + (DRAFTS if drafts else ())
    bad = [Case(name, index % 12, name, reason) for index, (name, reason) in enumerate(faults)]
    if smoke:
        selected = {"stale_pin", "patch_outside_scope", "interrupted_patch"}
        if drafts:
            selected.add("wrong_proof_statement")
        return tuple(ok[:1] + [case for case in bad if case.name in selected])
    return tuple(ok + bad)
