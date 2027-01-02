"""Does a published result carry over to this code? Compare every assumption, one by one."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, canonical, reference, seal, sha256, verify
from source_identity import git_object_id

from . import scope
from .catalogue import Catalogue, replication, standing

Read = Callable[[str, str, str], bytes | None]
"""(repository, commit, path) to the bytes there, or None."""

# How a link was found. The first two say that a paper and some code look alike, no more.
_WEAK = ("title_match", "citation")
INVALIDATED_BY = (
    "assumptions_revised",
    "code_changed",
    "catalogue_changed",
    "replication_reported",
    "source_withdrawn",
)


@dataclass(frozen=True)
class Finding:
    link: dict[str, Any]
    rows: tuple[dict[str, Any], ...]
    """One row per assumption: matched, violated or unknown, and why."""
    reasons: tuple[str, ...]
    replication: dict[str, str]

    @property
    def transferable(self) -> bool:
        """Nothing recorded stands against the transfer. Accepting a claim is #16 and a reviewer."""
        return not self.reasons


def _located(place: dict[str, Any], read: Read) -> str | None:
    content = read(place["repository"], place["commit"], place["path"])
    if content is None:
        return "location_missing"
    form = "sha1" if len(place["blob"]) == 40 else "sha256"
    if git_object_id("blob", content, form) != place["blob"]:
        return "location_changed"
    if not place["span"][0] <= place["span"][1] <= len(content.splitlines()):
        return "location_missing"
    return None


def compare(catalogue: Catalogue, link: str, read: Read) -> Finding:
    if link not in catalogue.links:
        raise ContractError("unknown_link")
    item = catalogue.links[link]
    version = catalogue.versions[item["version"]]
    result = catalogue.result(item["version"], item["result"])
    assert result is not None
    reasons = set(standing(catalogue, item["version"], item["result"]))
    if version["source_class"] == "vendor_claim":
        reasons.add("vendor_claim_only")
    fault = _located(item["implementation"], read)
    if fault:
        reasons.add(fault)
    if item["found_by"] in _WEAK:
        reasons.add("no_implementation_evidence")
    if not version["assumptions_complete"]:
        reasons.add("assumptions_unlisted")
    checks = {entry["assumption"]: entry for entry in item["comparisons"]}
    if len(checks) != len(item["comparisons"]) or not set(checks) <= set(result["assumptions"]):
        raise ContractError("unknown_assumption")
    rows = []
    for key in sorted(result["assumptions"]):
        assumed = next(entry for entry in version["assumptions"] if entry["id"] == key)
        text, condition = assumed["text"], assumed.get("condition")
        check = checks.get(key)
        status, why = "unknown", "not_compared"
        if check:
            status, why = check["status"], check["note"]
            fault = _located(check["evidence"], read) if check["evidence"] else "no_location"
            # Agreement needs a place in the code. Disagreement is kept even without one.
            if status == "matched" and fault:
                status, why = "unknown", fault
            if condition:
                # A number beats an opinion, but only downwards: it never upgrades a doubt.
                if "observed" not in check:
                    status, why = (status, why) if status != "matched" else ("unknown", "value_not_given")
                elif not scope.holds(condition, check["observed"]):
                    status, why = "violated", f"observed {condition['quantity']} {check['observed']}"
        rows.append({"assumption": key, "text": text, "status": status, "why": why})
        if status != "matched":
            reasons.add(f"assumption_{status}")
    return Finding(
        item,
        tuple(rows),
        tuple(sorted(reasons)),
        replication(catalogue, item["version"], item["result"]),
    )


def decide(
    catalogue: Catalogue,
    link: str,
    read: Read,
    *,
    record: Record,
    now: str,
    actor: dict[str, str],
    policy_epoch: int,
) -> Record:
    """Seal the comparison. The outcome is never PASS: this only prepares a claim for review."""
    if (
        verify(record)["envelope"]["kind"] != "literature.catalogue"
        or record["payload"] != catalogue.payload
    ):
        raise ContractError("catalogue_mismatch")
    found = compare(catalogue, link, read)
    version = catalogue.versions[found.link["version"]]
    result = catalogue.result(version["id"], found.link["result"])
    assert result is not None
    kinds = {key: result[key] for key in ("nature", "field") if key in result}
    schema = "1.1.0" if kinds else "1.0.0"
    if catalogue.payload["schema_version"] == "1.4.0":
        schema = "1.3.0"
    elif catalogue.payload["schema_version"] == "1.3.0":
        schema = "1.2.0"
    return seal(
        kind="literature.transfer",
        subject_id=f"literature:transfer:{sha256(link.encode())[7:39]}",
        payload={
            "schema_version": schema,
            "link": link,
            "version": version["id"],
            "version_digest": sha256(canonical(version)),
            "source_class": version["source_class"],
            "result": found.link["result"],
            "implementation": found.link["implementation"],
            "rows": list(found.rows),
            "transferable": found.transferable,
            "replication": found.replication,
            "rights": "NOT_VERIFIED",
            **kinds,
        },
        purpose="evidence",
        actor=actor,
        policy_epoch=policy_epoch,
        created_at=now,
        inputs=[reference("catalogue", record)],
        outcome="NO_DECISION",
        reasons=found.reasons or ("review_missing",),
        invalidated_by=INVALIDATED_BY,
    )


def checklist(record: Record) -> str:
    """The sealed comparison as a Markdown table a reviewer can walk through."""
    payload, place = record["payload"], record["payload"]["implementation"]
    decision = record["envelope"]["decision"]
    lines = [
        f"**{payload['version']}**, result `{payload['result']}`, against `{place['path']}` lines"
        f" {place['span'][0]}–{place['span'][1]}",
        "",
        "| Assumption | Status | Why |",
        "|---|---|---|",
        *(
            f"| {_cell(row['text'])} | {row['status']} | {_cell(row['why'])} |"
            for row in payload["rows"]
        ),
        "",
        *([f"- The source gives: {payload['nature']}, {payload['field']}"] if "nature" in payload else []),
        f"- Transferable: {'yes, pending review' if payload['transferable'] else 'no'}",
        f"- Outcome: `{decision['outcome']}`",
        "- Reasons: " + ", ".join(f"`{reason}`" for reason in decision["reasons"]),
        f"- Reproduction: {payload['replication']['reproduction']}."
        f" Replication: {payload['replication']['replication']}.",
        "- Rights to use the text: not verified",
        "",
    ]
    return "\n".join(lines)


def _cell(text: str) -> str:
    """Catalogue text is data. Keep it from breaking out of its cell."""
    for mark in "\\`*_[]<>|!#":
        text = text.replace(mark, "\\" + mark)
    return " ".join(text.split())
