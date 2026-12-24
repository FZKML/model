"""Whether a sentence stays inside what a run card covers."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, parse_time, payload_digest, validate

from .registration import check

Payload = dict[str, Any]
_SAYS = {
    "better": {"supported"}, "not_worse": {"supported"},
    "no_difference_shown": {"not_shown"}, "worse": {"worse"},
}


def check_claim(claim: Payload, card: Payload, registration: Payload) -> list[str]:
    """Reasons to refuse the sentence. Empty means that it is within scope, not that it is true."""
    validate(claim, "experiment/claim-1.0.0.json")
    validate(card, "experiment/card-1.0.0.json")
    check(registration)
    if claim["card"] != payload_digest(card) or card["registration"] != payload_digest(registration):
        raise ContractError("reference_mismatch")
    found = set()
    if claim["about"] != "this_synthetic_population":
        found.add("synthetic_evidence_only")
    if card["status"] != "analysed":
        found.add(f"card_{card['status']}")
    if card["standing"] == "exploratory":
        found.add("exploratory_only")
    primary = next(entry["id"] for entry in registration["endpoints"] if entry["primary"])
    if claim["endpoint"] != primary:
        found.add("endpoint_not_primary")
    if card["finding"] not in _SAYS[claim["direction"]]:
        found.add("finding_does_not_say_so")
    kind = registration["hypothesis"]["kind"]
    if claim["direction"] == "better" and kind == "not_worse":
        found.add("stronger_than_registered")
    if claim["direction"] != "worse" and {
        "subgroup_loss_before_removal", "subgroup_loss_not_ruled_out", "subgroup_loss_shown",
    } & set(card["problems"]):
        found.add("subgroup_loss_not_mentioned")

    tested = [cell for cell in registration["cells"] if cell["split"] == "test"]
    if set(claim["sites"]) - {cell["site"] for cell in tested}:
        found.add("extrapolates_to_other_sites")
    if set(claim["subgroups"]) - {cell["subgroup"] for cell in tested}:
        found.add("extrapolates_to_other_subgroups")
    if set(claim["sites"]) < {cell["site"] for cell in tested}:
        found.add("site_not_tested_alone")
    if claim["subgroups"]:
        found.add("subgroup_not_tested_alone")
    window = registration["population"]["time"]["test"]
    if (
        parse_time(claim["time"]["from"]) < parse_time(window["from"])
        or parse_time(claim["time"]["until"]) > parse_time(window["until"])
    ):
        found.add("extrapolates_in_time")
    return sorted(found)
