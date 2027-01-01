"""Replay a synthetic transcript against an exact, caller-selected round."""

from dataclasses import dataclass, field
from math import prod
from typing import Any

from fzkml_common import ContractError, Record, parse_time, payload_digest, reference, seal, verify

from .profiles import Profile, validate_context, validate_vector, weighted_mean

ACTOR = {"id": "tool:aggregation-round-replay", "role": "producer"}
_UNKNOWN = ("local_update_validity", "participant_confidentiality", "proof_validity",
            "release_authorization", "learning_quality")


def context_digest(context: dict[str, Any]) -> str:
    """Identify an evidence context using the shared payload digest."""
    return payload_digest({"kind": "synthetic_aggregation_context", "context": context})


def accepted_digest(scope: str, contributions: dict[str, dict[str, Any]]) -> str:
    """Identify the exact accepted set, in roster-independent canonical order."""
    return payload_digest({"scope": scope, "accepted": contributions})


def result_digest(scope: str, accepted: str, reservation: str, output: list[int]) -> str:
    """Pin a completed fixture's result to its reservation and accepted set."""
    return payload_digest({"scope": scope, "accepted": accepted, "reservation": reservation, "output": output})


def seal_transcript(
    context: dict[str, Any], events: list[dict[str, Any]], *, policy_epoch: int, at: str
) -> Record:
    """Seal producer observations. Use assess() to interpret the resulting record."""
    return seal(
        kind="aggregation_round.transcript", subject_id=f"synthetic:round:{context_digest(context)}",
        purpose="synthetic_test", actor=ACTOR, policy_epoch=policy_epoch, created_at=at,
        payload={"schema_version": "1.0.0", "context": context, "events": events}, outcome="NO_DECISION",
        invalidated_by=["context_changed", "policy_changed", "source_changed"],
    )


@dataclass
class _Round:
    context: dict[str, Any]
    profile: Profile
    scope: str
    phase: str = "collecting"
    enrolled: set[str] = field(default_factory=set)
    admitted: dict[str, dict[str, Any]] = field(default_factory=dict)
    unavailable: set[str] = field(default_factory=set)
    receipts: set[str] = field(default_factory=set)
    share_reports: set[str] = field(default_factory=set)
    accepted: str | None = None
    reservation: str | None = None
    completed: str | None = None

    def _require_phase(self, phase: str) -> None:
        if self.phase != phase:
            raise ContractError("forbidden_transition")

    def _participant(self, name: str) -> dict[str, Any]:
        for client in self.context["clients"]:
            if client["id"] == name:
                return client
        raise ContractError("ineligible_client")

    def _receipt(self, digest: str) -> None:
        if digest in self.receipts:
            raise ContractError("replayed_receipt")
        self.receipts.add(digest)

    def enroll(self, data: dict[str, Any]) -> None:
        self._require_phase("collecting")
        client = self._participant(data["client"])
        if data["client"] in self.enrolled:
            raise ContractError("duplicate_enrollment")
        if data["evidence"] != client["eligibility"]:
            raise ContractError("eligibility_mismatch")
        self._receipt(data["evidence"])
        self.enrolled.add(data["client"])

    def admit(self, data: dict[str, Any]) -> None:
        self._require_phase("collecting")
        name = data["client"]
        if name not in self.enrolled:
            raise ContractError("client_not_enrolled")
        if name in self.admitted:
            raise ContractError("duplicate_contribution")
        availability = data["availability"]
        if len(availability) != len(self.context["recipients"]) or {
            entry["recipient"] for entry in availability
        } != set(self.context["recipients"]):
            raise ContractError("availability_incomplete")
        if any(previous["commitment"] == data["commitment"] for previous in self.admitted.values()):
            raise ContractError("duplicate_commitment")
        if data["weight"] != self._participant(name)["weight"]:
            raise ContractError("weight_mismatch")
        validate_vector(data["vector"], width=prod(self.context["shape"]), bound=self.profile.input_bound)
        self._receipt(data["evidence"])
        for entry in availability:
            self._receipt(entry["receipt"])
        self.admitted[name] = data

    def freeze(self, data: dict[str, Any]) -> None:
        self._require_phase("collecting")
        if self.admitted.keys() != {client["id"] for client in self.context["clients"]}:
            raise ContractError("incomplete_accepted_set")
        expected = accepted_digest(self.scope, self.admitted)
        if data["accepted"] != expected:
            raise ContractError("accepted_set_mismatch")
        self.accepted = expected
        self.phase = "frozen"

    def dropout(self, data: dict[str, Any]) -> None:
        name, role = data["participant"], data["role"]
        if role == "client":
            self._require_phase("collecting")
            self._participant(name)
        elif name not in self.context["recipients"]:
            raise ContractError("unknown_recipient")
        elif name in self.unavailable:
            raise ContractError("duplicate_dropout")
        if self.phase not in ("collecting", "frozen", "reserved"):
            raise ContractError("forbidden_transition")
        self._receipt(data["evidence"])
        self.unavailable.add(name)
        available = (set(self.context["recipients"]) - self.unavailable) | self.share_reports
        if self.phase == "collecting" or len(available) < self.context["threshold"]:
            self.phase = "aborted"

    def reserve(self, data: dict[str, Any]) -> None:
        self._require_phase("frozen")
        if data["accepted"] != self.accepted:
            raise ContractError("accepted_set_mismatch")
        self._receipt(data["evidence"])
        self.reservation = data["evidence"]
        self.phase = "reserved"

    def share(self, data: dict[str, Any]) -> None:
        self._require_phase("reserved")
        recipient = data["recipient"]
        if recipient not in self.context["recipients"]:
            raise ContractError("unknown_recipient")
        if recipient in self.unavailable:
            raise ContractError("recipient_unavailable")
        if recipient in self.share_reports:
            raise ContractError("duplicate_share_report")
        if data["reservation"] != self.reservation:
            raise ContractError("reservation_mismatch")
        self._receipt(data["evidence"])
        self.share_reports.add(recipient)

    def complete(self, data: dict[str, Any]) -> None:
        self._require_phase("reserved")
        if data["reservation"] != self.reservation:
            raise ContractError("reservation_mismatch")
        if len(self.share_reports) < self.context["threshold"]:
            raise ContractError("threshold_unavailable")
        width = prod(self.context["shape"])
        validate_vector(data["output"], width=width, bound=self.profile.input_bound)
        rows = [(item["weight"], item["vector"]) for item in self.admitted.values()]
        _, rounded = weighted_mean(rows, width=width, profile=self.profile)
        if tuple(data["output"]) != rounded:
            raise ContractError("aggregate_mismatch")
        if any(abs(value) > self.profile.release_bound for value in rounded):
            raise ContractError("next_parent_outside_range")
        assert self.accepted is not None and self.reservation is not None  # Established by reserve().
        self.completed = result_digest(self.scope, self.accepted, self.reservation, data["output"])
        self.phase = "completed"

    def release(self, data: dict[str, Any]) -> None:
        self._require_phase("completed")
        if data["result"] != self.completed:
            raise ContractError("result_identity_mismatch")
        self._receipt(data["policy_receipt"])
        self._receipt(data["evidence"])
        self.phase = "released"

    def abort(self, data: dict[str, Any]) -> None:
        if self.phase in ("released", "aborted"):
            raise ContractError("forbidden_transition")
        self._receipt(data["evidence"])
        self.phase = "aborted"

    def apply(self, kind: str, data: dict[str, Any]) -> None:
        # The transcript schema admits only these event types and their exact fields.
        handlers = {
            "enroll": self.enroll, "admit": self.admit, "freeze": self.freeze, "dropout": self.dropout,
            "reserve": self.reserve, "share_report": self.share, "complete": self.complete,
            "release_report": self.release, "abort": self.abort,
        }
        handlers[kind](data)


def assess(transcript: Record, *, expected_context: str, policy_epoch: int, at: str) -> Record:
    """Return bounded replay evidence without performing a protocol, signing or releasing anything."""
    envelope, payload = verify(transcript)["envelope"], transcript["payload"]
    if (envelope["kind"], envelope["purpose"]) != ("aggregation_round.transcript", "synthetic_test"):
        raise ContractError("wrong_round_scope")
    context = payload["context"]
    profile = validate_context(context)
    if profile.disposition == "inactive_candidate":
        raise ContractError("inactive_candidate")
    scope = context_digest(context)
    if expected_context != scope:
        raise ContractError("context_mismatch")
    if type(policy_epoch) is not int or (policy_epoch != context["policy_epoch"]
                                         or policy_epoch != envelope["policy_epoch"]):
        raise ContractError("stale_policy_epoch")
    created = parse_time(envelope["created_at"])
    start = parse_time(context["opened_at"])
    expiry = parse_time(context["expires_at"])
    if start >= expiry or start > created:
        raise ContractError("invalid_round_window")
    if created > parse_time(at):
        raise ContractError("evidence_from_future")
    state = _Round(context, profile, scope)
    previous = start
    for sequence, event in enumerate(payload["events"], 1):
        instant = parse_time(event["at"])
        if sequence != event["sequence"] or instant < previous or instant > created:
            raise ContractError("event_order_mismatch")
        if event["context"] != scope:
            raise ContractError("event_context_mismatch")
        if instant > expiry and event["kind"] == "admit":
            raise ContractError("admission_window_expired")
        state.apply(event["kind"], event["data"])
        previous = instant

    result = {
        "schema_version": "1.0.0", "protocol": context["protocol"], "source": profile.source, "context": scope,
        "phase": state.phase, "events": len(payload["events"]), "enrolled": len(state.enrolled),
        "admitted": len(state.admitted), "share_reports": len(state.share_reports), "accepted": state.accepted,
        "result": state.completed, "disclosure": "possible_after_reservation" if state.reservation else "unassessed",
        "arithmetic": "matches_fixture" if state.completed else "unassessed",
        "release_report": "recorded_fixture" if state.phase == "released" else "unassessed",
        **dict.fromkeys(_UNKNOWN, "NOT_ASSESSED"), "independent_review": "NOT_OBTAINED",
    }
    return seal(
        kind="aggregation_round.assessment", subject_id=f"{envelope['subject']['id']}#assessment",
        purpose="synthetic_test", actor=ACTOR, created_at=at, policy_epoch=policy_epoch,
        payload=result, inputs=[reference("transcript", transcript)], outcome="NO_DECISION",
        reasons=[f"round_{state.phase}"], invalidated_by=["context_changed", "policy_changed", "source_changed"],
    )
