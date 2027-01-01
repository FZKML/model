"""Public algorithm identifiers and deliberately narrow fixture policy profiles.

The table describes selected API shapes and the assumptions that an external
operator would need to establish. It confers no permission to use a primitive.
"""

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Algorithm:
    category: str
    standard: str
    purpose: str
    parameters: tuple[tuple[str, int], ...]
    actions: tuple[tuple[str, str | None], ...]
    authentication: str
    assumptions: tuple[str, ...]
    eligibility: str = "fixture_only"


ALGORITHMS = MappingProxyType({
    "aes_256_ctr": Algorithm(
        "symmetric_encryption", "sp800_38a_2001", "legacy_archive", (("counter_bytes", 16), ("key_bits", 256)),
        (("decrypt_legacy", "encryption"),), "verified_external",
        ("archive_authentication_checked", "key_origin_known"), "legacy_read_only",
    ),
    "aes_256_gcm": Algorithm(
        "authenticated_encryption", "sp800_38d_2007", "protected_payload",
        (("key_bits", 256), ("nonce_bytes", 12), ("tag_bytes", 16)),
        (("seal_payload", "encryption"), ("open_payload", "encryption")), "native_aead",
        ("nonce_uniqueness_external", "associated_data_bound"),
    ),
    "sha_256": Algorithm(
        "hashing", "fips180_4_2015", "artifact_integrity", (("digest_bytes", 32),), (("hash_bytes", None),), "none",
        ("trusted_expected_digest",),
    ),
    "ed25519": Algorithm(
        "digital_signature", "rfc8032_2017", "artifact_authenticity", (("signature_bytes", 64),),
        (("sign_artifact", "signing"), ("verify_signature", "verification")), "none",
        ("trust_anchor_authenticated", "signature_context_bound"),
    ),
    "ml_kem_768": Algorithm(
        "key_encapsulation", "fips203_2024", "session_establishment",
        (("ciphertext_bytes", 1088), ("shared_secret_bytes", 32)),
        (("encapsulate", "encapsulation"), ("decapsulate", "decapsulation")), "none",
        ("peer_authentication_external", "session_context_bound"), "pqc_research",
    ),
    "hkdf_sha256": Algorithm(
        "key_derivation", "rfc5869_2010", "protocol_derivation", (("output_bytes", 32),),
        (("derive_key", "derivation"),), "none", ("context_label_bound", "input_key_source_approved"),
    ),
    "commitment_fixture": Algorithm(
        "commitment", "fixture_commitment_v1", "statement_binding", (("format_version", 1),),
        (("check_opening", "commitment_context"),), "none", ("commitment_context_bound",),
    ),
    "verifier_fixture": Algorithm(
        "zero_knowledge_proof", "fixture_verifier_v1", "proof_verification", (("format_version", 1),),
        (("verify_proof", "verification"),), "none", ("statement_and_key_bound",),
    ),
    "ml_dsa_65": Algorithm(
        "digital_signature", "fips204_2024", "artifact_authenticity", (("signature_bytes", 3309),),
        (("sign_artifact", "signing"), ("verify_signature", "verification")), "none",
        ("trust_anchor_authenticated", "signature_context_bound"), "pqc_research",
    ),
})

TRANSITIONS = MappingProxyType({
    "generate": (frozenset({None}), "generated"),
    "store": (frozenset({"generated"}), "active"),
    "rotate": (frozenset({"active"}), "retired"),
    "revoke": (frozenset({"generated", "active", "retired"}), "revoked"),
    "compromise": (frozenset({"generated", "active", "retired", "revoked"}), "compromised"),
    "destroy": (frozenset({"retired", "revoked", "compromised"}), "destroyed"),
})
