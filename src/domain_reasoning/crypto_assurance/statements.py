"""Feed named crypto fixture observations to the existing typed-statement recipe."""

from collections.abc import Callable
from dataclasses import dataclass

from claim_graph import Graph, edge, node, scope
from domain_reasoning import Desk as ReasoningDesk
from fzkml_common import ContractError, Record, canonical, reference, seal, sha256

from .assurance import PROFILE, PRODUCER, VECTOR, Desk, _get, assess, digest


@dataclass(frozen=True)
class StatementEvidence:
    """Inputs for the host's quote-authorized S08 RecipeBinding."""

    proposal: Record
    desk: ReasoningDesk
    graph: Record
    assumptions: tuple[str, ...]


def reasoning_inputs(
    operation: Record, desk: Desk, *, live: Callable[[], Desk], claim: str = "supported_under_assumptions",
) -> StatementEvidence:
    """Publish only an exact known-answer observation into the claim-graph recipe."""
    checked = assess(operation, desk)
    report = checked["payload"]
    if report["vector_state"] not in {"match", "mismatch"}:
        raise ContractError("crypto_named_observation_missing")
    profile = _get(desk, report["profile"], PROFILE)
    vector = _get(desk, report["vector"], VECTOR)
    revision = profile["payload"]["implementation"]["revision"]
    identity = digest(operation)
    subject = f"synthetic:kat:{report['algorithm']}:{identity}"
    about = scope(subject, revision, "named_vector_agrees", "conformance", "cases",
                  {"profile": [report["profile"]], "vector": [report["vector"]]})
    author, expiry = PRODUCER["id"], report["expires_at"]
    proposition = node(subject + ":claim", "proposition", revision, digest(checked), author=author, scope=about,
                       expires_at=expiry, limitations=["Only the named synthetic fixture was checked."])
    observed = node(subject + ":observation", "observation", revision, digest(vector), author=author, scope=about,
                    method="test", outcome="PASS" if report["vector_state"] == "match" else "FAIL", expires_at=expiry)
    assumptions = [node(code, "assumption", revision, sha256(canonical([identity, code])), author=author, expires_at=expiry)
                   for code in report["assumptions"]]
    linked = Graph([proposition, observed, *assumptions],
                   [edge("supports", observed, proposition),
                    *(edge("depends_on", proposition, assumption) for assumption in assumptions)])
    graph = seal(kind="claim.graph", subject_id=subject + ":graph", purpose="evidence", actor=PRODUCER,
                 policy_epoch=desk.epoch, created_at=desk.now, outcome="NO_DECISION", reasons=["named_vector_only"],
                 payload=linked.payload, inputs=[reference("assessment", checked)])
    proposal = seal(
        kind="domain_reasoning.proposal", subject_id=subject + ":proposal", purpose="evidence",
        actor={"id": "tool:crypto-statement-proposal", "role": "producer"}, policy_epoch=desk.epoch, created_at=desk.now,
        payload={"schema_version": "1.0.0", "treat_as": "data", "family": "cryptographic_assumption", "recipe": "1.0.0",
                 "claim": claim, "subject": {"id": subject, "revision": revision}, "target": proposition["id"],
                 "evidence": [{"role": "graph", "digest": digest(graph)}], "computation": None, "assumptions": [],
                 "explanation": None, "limits": {"evidence_bytes": 64 * 1024}},
    )

    def revoked(key: str) -> bool:
        snapshot = live()
        if snapshot.is_revoked(key):
            return True
        if key not in {digest(graph), graph["envelope"]["subject"]["id"]}:
            return False
        return snapshot.epoch != desk.epoch or assess(operation, snapshot)["payload"] != report

    return StatementEvidence(proposal, ReasoningDesk({digest(graph): graph}, desk.now, is_revoked=revoked),
                             graph, tuple(report["assumptions"]))
