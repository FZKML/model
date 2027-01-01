"""Prepare the exact scope and test evidence for a reviewer."""

from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, verify

from .domains import SPECIALTIES, PathMap, required_domains


def _test_result(id: str, digest: str | None, records: Mapping[str, Record], commit: str) -> dict[str, Any]:
    record = records.get(digest) if digest is not None else None
    status, checks = "MISSING", []
    if record is not None:
        payload = record["payload"]
        if record["envelope"]["kind"] != "common.receipt":
            status = "WRONG_KIND"
        elif payload["source_commit"] != commit:
            status = "REVISION_MISMATCH"
        elif not payload["source_clean"]:
            status = "DIRTY_TREE"
        else:
            status = "RECORDED"
            checks = [{key: check[key] for key in ("expected_exit", "observed_exit", "tests_run", "tests_skipped", "output_digest")}
                      for check in payload["checks"]]
    return {"id": id, "receipt": digest, "status": status, "checks": checks}


def prepare_packet(
    request: Record, *, evidence: Iterable[Record], tests: Mapping[str, str | None],
    assumptions: Iterable[str], maps: PathMap, now: str,
) -> Record:
    """Summarize records after the register authenticates the current request."""
    body, envelope = request["payload"], request["envelope"]
    authorized = set(body["evidence"])
    records = {}
    for item in evidence:
        verify(item)
        digest = item["envelope"]["digest"]
        if digest not in authorized:
            raise ContractError("evidence_not_requested")
        records[digest] = item
    if any(digest is not None and digest not in authorized for digest in tests.values()):
        raise ContractError("evidence_not_requested")

    domains = set(body["domains"]) | required_domains(body["repository"], body["paths"], maps)
    return seal(
        kind="reviewer.packet",
        subject_id=f"review-packet:{envelope['digest']}",
        payload={
            "schema_version": "1.0.0",
            "request": envelope["digest"],
            "repository": body["repository"],
            "base_commit": body["base_commit"],
            "head_commit": body["head_commit"],
            "diff_digest": body["diff_digest"],
            "paths": sorted(body["paths"]),
            "required_domains": sorted(domains),
            "specialties": sorted(name for name, needed in SPECIALTIES.items() if needed <= domains),
            "evidence": sorted(authorized),
            "missing_evidence": sorted(authorized - records.keys()),
            "assumptions": sorted(set(assumptions)),
            "tests": [_test_result(name, digest, records, body["head_commit"]) for name, digest in sorted(tests.items())],
            "independent_acceptance": "NOT_OBTAINED",
            "authority": "NONE",
        },
        purpose="review",
        actor={"id": "tool:review_packet", "role": "producer"},
        policy_epoch=envelope["policy_epoch"],
        created_at=now,
        inputs=[reference("review_request", request), *(reference("evidence", records[key]) for key in sorted(records))],
        outcome="NO_DECISION",
        reasons=["review_preparation_only"],
        invalidated_by=["source_commit_changed", "review_changed", "evidence_superseded", "policy_epoch_advanced"],
    )
