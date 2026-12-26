"""Mock transports and a driver that walks one synthetic acquisition."""

from pathlib import Path
from typing import Any

from fzkml_common import Record, seal, sha256
from intake import Acquisitions, Response
from rights_support import RightsWorld
from source_identity import expect_identity
from source_support import subject
from support import digest
from trust_boundary import Principal
from trust_support import LATER, T0, T1

CONTENT = b"synthetic artifact bytes " * 40
FETCHER = "worker:fetcher"
ORIGIN = "https://files.invalid/bundle"
STEPS = ("submit", "source", "rights", "approve", "fetch", "verify", "index", "publish")


class MockTransport:
    """Serves scripted responses and records every URL it was asked for."""

    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses) or [Response(200, [CONTENT[:100], CONTENT[100:]])]
        self.urls: list[str] = []

    def open(self, url: str, timeout_seconds: float) -> Response:
        assert timeout_seconds > 0
        self.urls.append(url)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        assert isinstance(response, Response)
        return response


class IntakeWorld(RightsWorld):
    def __init__(self, directory: Path) -> None:
        super().__init__(str(directory / "store.sqlite"), str(directory / "ledger.sqlite"))
        fetcher = Principal(
            FETCHER, "acquisition", frozenset({"capability_holder", "rights_requester"}), "org-w", LATER
        )
        self.authority.enroll(fetcher, "fetcher", b"fetcher".ljust(32, b"-"), LATER)
        self.time = 0.0
        self.intake = Acquisitions(self.engine, self.gate, directory / "bytes", lambda: self.time)
        self.serial = self.ledger.count("rights.decision") * 1000

    def expected(self, content: bytes = CONTENT) -> Record:
        return self.add(expect_identity(
            digest=sha256(content), size=len(content), type="acquired_artifact", ecosystem="synthetic",
            owner="org:alpha", locator={"name": "bundle", "artifact_class": "other"}, revision="r1",
            actor={"id": FETCHER, "role": "observer"}, purpose="acquisition", observed_at=T0,
            policy_epoch=self.store.epoch,
        ))

    def plan(self, source: Record, name: str = "plan", **changes: Any) -> Record:
        payload = {
            "schema_version": "1.0.0", "identity": subject(source),
            "artifact_digest": source["payload"]["artifact"]["digest"],
            "size": source["payload"]["artifact"]["size"], "requester": FETCHER, "origin": ORIGIN,
            "allowed_hosts": ["cdn.invalid", "files.invalid"], "max_redirects": 2,
            "timeout_seconds": 60, "max_bytes": 1 << 16, "destination": "quarantine",
            "expires_at": "2030-01-01T06:00:00Z", **changes,
        }
        return seal(
            kind="acquisition.plan", subject_id=f"synthetic:{name}", payload=payload, purpose="acquisition",
            actor={"id": FETCHER, "role": "requester"}, policy_epoch=self.store.epoch, created_at=T0,
        )

    def start(self, **changes: Any) -> tuple[Record, str]:
        source = self.expected()
        self.grant(
            source, "bundle", principals=[FETCHER],
            operations=["acquisition", "storage", "indexing", "retrieval"],
        )
        return source, self.intake.discover(self.plan(source, **changes), T0)

    def rights(self, *operations: str, now: str = T1) -> list[Record]:
        source = self.store.records.history("source.identity")[0]
        found = []
        for operation in operations:
            statement = self.as_fetcher("rights.request", "rights_requester", {
                "operation": operation, "declared_purpose": "internal_research",
                "audience": "organization", "accepted_conditions": [],
                "sources": [{
                    "identity": subject(source), "revision": source["payload"]["revision"],
                    "artifact_digest": source["payload"]["artifact"]["digest"],
                }],
            })
            found.append(self.engine.decide(statement, now))
        return found

    def as_fetcher(self, kind: str, role: str, payload: dict[str, Any]) -> Any:
        self.serial += 1
        return self.authority.sign("fetcher", seal(
            kind=kind, subject_id=f"synthetic:fetcher:{self.serial}",
            payload={"schema_version": "1.0.0", **payload}, purpose="acquisition",
            actor={"id": FETCHER, "role": role}, policy_epoch=self.store.epoch, created_at=T0,
        ))

    def finding(self, acquisition: str, action: str, by: str = "reviewer", **changes: Any) -> Any:
        """A review with a unique expiry, so two reviews never have the same digest."""
        self.serial += 1
        expires = f"2030-02-01T{self.serial // 3600 % 24:02}:{self.serial // 60 % 60:02}:{self.serial % 60:02}Z"
        options = {"action": action, "resource": self.intake.resource(acquisition), "expires_at": expires}
        return self.review(by=by, **{**options, **changes})

    def order(self, acquisition: str, order: str, by: str = "reviewer", role: str = "reviewer") -> Any:
        self.serial += 1
        return self.say(by, "acquisition.order", role, {
            "acquisition": acquisition, "order": order, "reason": "synthetic_reason",
        }, subject_id=f"synthetic:order:{self.serial}")

    def fetch(self, acquisition: str, transport: Any = None, now: str = T1, **changes: Any) -> Record:
        resource = self.intake.resource(acquisition)
        self.serial += 1
        capability = self.say("issuer", "trust.capability", "capability_issuer", {
            "edge": "e01", "action": "acquire", "holder": FETCHER, "resource": resource,
            "data_class": "internal", "not_before": T0, "expires_at": "2030-01-01T00:15:00Z",
        }, subject_id=f"synthetic:capability:{self.serial}")
        options = {
            "request": self.as_fetcher("trust.request", "capability_holder", {
                "capability": capability["record"]["envelope"]["digest"], "action": "acquire",
                "resource": resource,
            }),
            "capability": capability, "review": self.finding(acquisition, "acquire"),
            "decisions": self.rights("acquisition", "storage"),
        }
        return self.intake.fetch(
            acquisition, transport or MockTransport(), now=now, **{**options, **changes}
        )

    def step(self, name: str, acquisition: str, now: str = T1) -> Record:
        intake = self.intake
        if name == "submit":
            return intake.submit(acquisition, now)
        if name == "source":
            return intake.accept_source(acquisition, self.finding(acquisition, "source_review"), now)
        if name == "rights":
            return intake.accept_rights(acquisition, self.rights("acquisition", "storage"), now)
        if name == "approve":
            return intake.approve(acquisition, self.finding(acquisition, "security_review"), now)
        if name == "fetch":
            return self.fetch(acquisition, now=now)
        if name == "verify":
            return intake.verify(acquisition, self.rights("storage", now=now), now)
        if name == "index":
            return intake.index(acquisition, digest("1"), self.rights("indexing"), now)
        return intake.publish(
            acquisition, self.finding(acquisition, "publish"), self.rights("retrieval"), now
        )

    def advance(self, acquisition: str, until: str) -> None:
        """Run every step up to and including ``until``."""
        for name in STEPS[: STEPS.index(until) + 1]:
            self.step(name, acquisition)
