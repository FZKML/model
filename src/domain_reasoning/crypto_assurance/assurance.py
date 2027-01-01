"""Check sealed synthetic operation, custody and known-answer metadata."""

from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify

from .catalogue import ALGORITHMS, TRANSITIONS

PROFILE = "crypto_assurance.profile"
OPERATION = "crypto_assurance.operation"
KEY = "crypto_assurance.key_event"
VECTOR = "crypto_assurance.vector"
ASSESSMENT = "crypto_assurance.assessment"
MIGRATION = "crypto_assurance.migration"
MAX_HISTORY = 32
PRODUCER = {"id": "tool:crypto-assurance", "role": "producer"}
UNQUALIFIED = {"synthetic": True, "authority": "NONE", "independent_acceptance": "NOT_OBTAINED"}


@dataclass(frozen=True)
class Answer:
    """A host-pinned public vector entry. Only digests of public values cross the API."""

    source: str
    input_digest: str
    expected: str


@dataclass(frozen=True)
class Desk:
    """Current trusted views supplied by the offline host."""

    records: Mapping[str, Record]
    approved_profiles: Set[str]
    key_heads: Mapping[str, str]
    answers: Mapping[tuple[str, str], Answer]
    now: str
    epoch: int
    is_revoked: Callable[[str], bool] = lambda _: False


class _Denied(ContractError):
    """The evidence establishes a policy violation or an exact answer mismatch."""


def digest(record: Record) -> str:
    return record["envelope"]["digest"]


def _check_record(record: Record, kind: str) -> dict[str, Any]:
    env = verify(record)["envelope"]
    if (env["kind"] != kind or env["purpose"] != "synthetic_test"
        or (kind in {PROFILE, OPERATION, KEY, VECTOR} and env["decision"]["outcome"] != "NO_DECISION")):
        raise ContractError("crypto_record_scope")
    return env


def _current(record: Record, desk: Desk, kind: str, *, historical: bool = False) -> dict[str, Any]:
    env = _check_record(record, kind)
    if (env["policy_epoch"] > desk.epoch if historical else env["policy_epoch"] != desk.epoch):
        raise ContractError("crypto_policy_stale")
    if parse_time(env["created_at"]) > parse_time(desk.now):
        raise ContractError("crypto_evidence_from_future")
    if any(desk.is_revoked(key) for key in (env["digest"], env["subject"]["id"], env["actor"]["id"])):
        raise _Denied("crypto_input_revoked")
    if not historical and parse_time(record["payload"]["expires_at"]) <= parse_time(desk.now):
        raise ContractError("crypto_evidence_expired")
    return env


def _get(desk: Desk, exact: str, kind: str, *, historical: bool = False) -> Record:
    record = desk.records.get(exact)
    if record is None:
        raise ContractError("crypto_evidence_missing")
    env = _current(record, desk, kind, historical=historical)
    if env["digest"] != exact:
        raise ContractError("crypto_evidence_pin_mismatch")
    if env["actor"]["role"] in {"agent", "model", "proposer", "specialist"}:
        raise ContractError("crypto_untrusted_producer")
    return record


def _profile(desk: Desk, exact: str) -> Record:
    if exact not in desk.approved_profiles:
        raise ContractError("crypto_profile_not_approved")
    profile = _get(desk, exact, PROFILE)
    body = profile["payload"]
    algorithm = ALGORITHMS[body["algorithm"]]
    if (body["category"], body["standard"], body["purpose"], body["parameters"], body["assumptions"]) != (
        algorithm.category, algorithm.standard, algorithm.purpose, dict(algorithm.parameters), sorted(algorithm.assumptions)
    ):
        raise _Denied("crypto_profile_policy_mismatch")
    return profile


def _transition(previous: Record | None, event: Record) -> None:
    env, row = event["envelope"], event["payload"]
    prior = previous["payload"] if previous is not None else None
    action, state = row["action"], row["state"]
    allowed, expected = TRANSITIONS[action]
    if (prior["state"] if prior else None) not in allowed or state != expected:
        raise _Denied("crypto_key_transition")
    links = [edge for edge in env["inputs"] if edge["role"] == "supersedes"]
    if links != ([reference("supersedes", previous)] if previous is not None else []):
        raise _Denied("crypto_key_history_link")
    if env["subject"]["id"] != row["handle"]:
        raise _Denied("crypto_key_history_link")
    if previous is not None:
        old_env = previous["envelope"]
        fields = ("handle", "profile", "role", "expires_at", "replaces")
        if (any(prior[key] != row[key] for key in fields)
            or parse_time(env["created_at"]) <= parse_time(old_env["created_at"])
            or env["policy_epoch"] < old_env["policy_epoch"]):
            raise _Denied("crypto_key_history_link")
    if action in {"generate", "store"} and parse_time(env["created_at"]) >= parse_time(row["expires_at"]):
        raise _Denied("crypto_key_expired")
    actor = env["actor"]["id"]
    if action == "generate" and row["custodian"] is not None:
        raise _Denied("crypto_key_custody")
    if action == "store" and (row["custodian"] != actor or actor == previous["envelope"]["actor"]["id"]):
        raise _Denied("crypto_key_custody")
    if prior and action not in {"store", "destroy"} and row["custodian"] != prior["custodian"]:
        raise _Denied("crypto_key_custody")
    if action == "destroy" and row["custodian"] is not None:
        raise _Denied("crypto_key_custody")
    if ((action == "rotate") != (row["replacement"] is not None)
        or row["handle"] in {row["replaces"], row["replacement"]}):
        raise _Denied("crypto_key_rotation")


def _key_chain(desk: Desk, handle: str, expected_head: str) -> list[Record]:
    if desk.is_revoked(handle):
        raise _Denied("crypto_key_revoked")
    if desk.key_heads.get(handle) != expected_head:
        raise ContractError("crypto_key_head_stale")
    chain = []
    head = expected_head
    while head is not None:
        if len(chain) >= MAX_HISTORY:
            raise ContractError("crypto_key_history_too_long")
        record = _get(desk, head, KEY, historical=True)
        if record["envelope"]["subject"]["id"] != handle:
            raise _Denied("crypto_key_history_link")
        chain.append(record)
        links = [item["digest"] for item in record["envelope"]["inputs"] if item["role"] == "supersedes"]
        head = links[0] if links else None
    chronological = list(reversed(chain))
    for index, record in enumerate(chronological):
        _transition(chronological[index - 1] if index else None, record)
    return chronological


def key_event(
    desk: Desk, *, handle: str, profile: str, role: str, action: str, actor: str, expires_at: str,
    previous: Record | None = None, replaces: str | None = None, replacement: str | None = None,
) -> Record:
    """Rehearse one append-only custody transition against the host's current heads."""
    approved = _get(desk, profile, PROFILE, historical=True) if action in {"revoke", "compromise", "destroy"} else _profile(desk, profile)
    if role not in dict(ALGORITHMS[approved["payload"]["algorithm"]].actions).values() or action not in TRANSITIONS:
        raise _Denied("crypto_key_transition")
    history = _key_chain(desk, handle, digest(previous)) if previous is not None else []
    if (not history and handle in desk.key_heads) or (history and history[-1] != previous):
        raise ContractError("crypto_key_head_stale")
    prior = history[-1]["payload"] if history else None
    # A compromised or expired key can still be destroyed. It cannot authorize use.
    custodian = actor if action == "store" else None if action == "destroy" or prior is None else prior["custodian"]
    links = [reference("profile", approved)]
    if action == "rotate":
        if replacement is None or replacement not in desk.key_heads:
            raise _Denied("crypto_key_rotation")
        candidate = _key_chain(desk, replacement, desk.key_heads[replacement])[-1]
        row = candidate["payload"]
        if ((row["state"], row["profile"], row["role"], row["replaces"]) != ("active", profile, role, handle)
            or parse_time(row["expires_at"]) <= parse_time(desk.now)):
            raise _Denied("crypto_key_rotation")
        links.append(reference("replacement", candidate))
    event = seal(
        kind=KEY, subject_id=handle, purpose="synthetic_test", actor={"id": actor, "role": "producer"},
        policy_epoch=desk.epoch, created_at=desk.now, previous=previous, inputs=links, outcome="NO_DECISION",
        reasons=["synthetic_custody_only"],
        payload={"schema_version": "1.0.0", "synthetic": True, "handle": handle, "profile": profile, "role": role,
                 "action": action, "state": TRANSITIONS[action][1], "replaces": replaces, "replacement": replacement,
                 "custodian": custodian, "expires_at": expires_at},
    )
    _transition(previous, event)
    return event


def _check_vector(desk: Desk, operation: Record, profile: Record) -> Record:
    op = operation["payload"]
    if op["vector"] is None:
        raise ContractError("crypto_vector_missing")
    vector = _get(desk, op["vector"], VECTOR)
    entry = vector["payload"]
    if vector["envelope"]["actor"]["id"] in {operation["envelope"]["actor"]["id"], profile["envelope"]["actor"]["id"]}:
        raise ContractError("crypto_vector_producer_overlap")
    if (entry["profile"], entry["action"], entry["implementation"], entry["case"], entry["input"]) != (
        digest(profile), op["action"], profile["payload"]["implementation"], op["case"], op["input"]
    ):
        raise ContractError("crypto_vector_scope")
    expected = desk.answers.get((digest(profile), entry["case"]))
    if expected is None:
        raise ContractError("crypto_vector_unregistered")
    if (entry["source"], entry["input"], entry["expected"]) != (expected.source, expected.input_digest, expected.expected):
        raise ContractError("crypto_vector_reference_mismatch")
    return vector


def assess(operation: Record, desk: Desk) -> Record:
    """Check policy and a known answer. A positive result is a scoped fixture observation."""
    _check_record(operation, OPERATION)
    row = operation["payload"]
    verdict, vector_state = "unknown", "not_assessed"
    links = [reference("operation", operation)]
    dependencies = {digest(operation), operation["envelope"]["subject"]["id"], operation["envelope"]["actor"]["id"]}
    until = row["expires_at"]

    def use(role: str, record: Record) -> None:
        nonlocal until
        links.append(reference(role, record))
        env = record["envelope"]
        dependencies.update((env["digest"], env["subject"]["id"], env["actor"]["id"]))
        until = min(until, record["payload"]["expires_at"])

    try:
        _current(operation, desk, OPERATION)
        profile = _profile(desk, row["profile"])
        use("profile", profile)
        expected = profile["payload"]
        if (row["algorithm"], row["standard"], row["category"], row["purpose"], row["parameters"], row["assumptions"],
            row["implementation"]) != (
            expected["algorithm"], expected["standard"], expected["category"], expected["purpose"],
            expected["parameters"], expected["assumptions"], expected["implementation"]
        ):
            raise _Denied("crypto_operation_policy_mismatch")
        algorithm = ALGORITHMS[row["algorithm"]]
        actions = dict(algorithm.actions)
        if row["action"] not in actions:
            raise _Denied("crypto_action_forbidden")
        if row["authentication"] != algorithm.authentication:
            raise _Denied("crypto_authentication_required")
        role = actions[row["action"]]
        if role is None and (row["key_handle"] is not None or row["key_head"] is not None):
            raise _Denied("crypto_unexpected_key")
        if role is not None:
            if row["key_handle"] is None or row["key_head"] is None:
                raise ContractError("crypto_key_evidence_missing")
            chain = _key_chain(desk, row["key_handle"], row["key_head"])
            for event in chain:
                use("key_event", event)
            key = chain[-1]["payload"]
            if key["state"] != "active" or parse_time(key["expires_at"]) <= parse_time(desk.now):
                raise _Denied("crypto_key_inactive")
            if (key["profile"], key["role"]) != (row["profile"], role):
                raise _Denied("crypto_key_purpose_mismatch")
        vector = _check_vector(desk, operation, profile)
        use("vector", vector)
        if vector["payload"]["expected"] != vector["payload"]["observed"]:
            vector_state = "mismatch"
            raise _Denied("crypto_vector_mismatch")
        verdict, vector_state, reason = "eligible_fixture", "match", "crypto_named_fixture_matches"
    except _Denied as error:
        verdict, reason = "denied", error.code
    except ContractError as error:
        reason = error.code

    return seal(
        kind=ASSESSMENT, subject_id="assessment:" + digest(operation), purpose="synthetic_test", actor=PRODUCER,
        policy_epoch=desk.epoch, created_at=desk.now, inputs=links,
        outcome="FAIL" if verdict == "denied" else "NO_DECISION", reasons=[reason],
        invalidated_by=["library_changed", "policy_changed", "key_state_changed", "evidence_revoked", "expired"],
        payload={"schema_version": "1.0.0", **UNQUALIFIED, "operation": digest(operation), "algorithm": row["algorithm"],
                 "profile": row["profile"], "vector": row["vector"], "result": verdict, "vector_state": vector_state,
                 "reason": reason, "dependencies": sorted(dependencies), "expires_at": until,
                 "assumptions": sorted(row["assumptions"])},
    )


def migration(source: str, target: str, desk: Desk) -> Record:
    """Plan a reviewable PQ migration comparison with no deployment decision."""
    links, state = [], "insufficient_evidence"
    try:
        old, new = _profile(desk, source), _profile(desk, target)
        links = [reference("source", old), reference("target", new)]
        before, after = old["payload"], new["payload"]
        candidate = ALGORITHMS[after["algorithm"]]
        prior = ALGORITHMS[before["algorithm"]]
        state = "research_candidate" if candidate.eligibility == "pqc_research" and (
            prior.eligibility == "fixture_only" and (prior.category, prior.purpose) == (candidate.category, candidate.purpose)
        ) else "incomparable"
    except ContractError:
        pass
    return seal(
        kind=MIGRATION, subject_id=f"migration:{source}/{target}", purpose="synthetic_test", actor=PRODUCER,
        policy_epoch=desk.epoch, created_at=desk.now, inputs=links, outcome="NO_DECISION", reasons=[state],
        invalidated_by=["policy_changed", "library_changed", "evidence_revoked"],
        payload={"schema_version": "1.0.0", **UNQUALIFIED, "source": source, "target": target, "status": state,
                 "activation": "NOT_OBTAINED",
                 "required": ["verify_implementation_and_vectors", "check_protocol_versions_and_peers",
                              "inventory_keys_and_dependencies", "rehearse_rotation_and_rollback",
                              "obtain_independent_review_and_owner_authorization"]},
    )
