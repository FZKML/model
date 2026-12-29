"""What is wrong with a registration before anything runs, and what an amendment changed."""

from __future__ import annotations

from typing import Any

from fzkml_common import ContractError, parse_time, payload_digest, validate

from .overlap import Membership, assess

Payload = dict[str, Any]
REGISTRATION = "experiment/registration-1.0.0.json"
# Without these a reader cannot tell whether the arms are matched.
MATCHED = {"initialization", "model", "objective", "optimizer", "preprocessing", "training_population", "tuning_budget"}
# Changing one of these after seeing results makes the new analysis exploratory.
DECISIVE = (
    "hypothesis", "arms", "factor", "population", "cells", "federation", "endpoints", "subgroups", "analysis", "budget",
    "membership",
)


def _distinct(items: list[Any]) -> None:
    if len(set(items)) != len(items):
        raise ContractError("duplicate_id")


def check(item: Payload) -> None:
    """Refuse what contradicts itself."""
    versioned = isinstance(item, dict) and item.get("schema_version") == "1.1.0"
    schema = "experiment/registration-1.1.0.json" if versioned else REGISTRATION
    validate(item, schema)
    for key in ("arms", "cells", "endpoints", "subgroups"):
        _distinct([entry["id"] for entry in item[key]])
    for arm in item["arms"]:
        _distinct([entry["name"] for entry in arm["settings"]])
    if {arm["role"] for arm in item["arms"]} != {"baseline", "treatment"}:
        raise ContractError("arms_mismatch", "one baseline and one treatment")
    if sum(entry["primary"] for entry in item["endpoints"]) != 1:
        raise ContractError("primary_endpoint_mismatch")
    for window in item["population"]["time"].values():
        if parse_time(window["until"]) <= parse_time(window["from"]):
            raise ContractError("empty_window")
    analysis = item["analysis"]
    if analysis["error"]["num"] >= analysis["error"]["den"]:
        raise ContractError("invalid_error_rate")
    if analysis["minimum_pairs"] > len(analysis["seeds"]):
        raise ContractError("too_few_seeds")
    dropout = item["federation"]["dropout"]
    if not 0 <= dropout["num"] <= dropout["den"]:
        raise ContractError("invalid_dropout")


def design_problems(item: Payload) -> list[str]:
    """Defects of design that no result can repair."""
    check(item)
    found: set[str] = set()
    population, cells = item["population"], item["cells"]

    splits: dict[str, set[str]] = {}
    for cell in cells:
        splits.setdefault(cell["members"], set()).add(cell["split"])
    if any(len(names) > 1 for names in splits.values()):
        found.add("split_overlap")
    if len(splits) < len(cells):
        found.add("records_counted_twice")
    if population["split_unit"] == "record":
        # One person's records may then sit on both sides.
        found.add("split_unit_allows_leakage")
    if parse_time(population["time"]["train"]["until"]) > parse_time(population["time"]["test"]["from"]):
        found.add("training_time_reaches_test_time")

    sites = set(population["sites"])
    absent = {entry["site"] for entry in population["missing_sites"]}
    if any(cell["site"] not in sites for cell in cells) or absent & {cell["site"] for cell in cells}:
        found.add("cell_outside_population")
    tested = [cell for cell in cells if cell["split"] == "test"]
    if not any(cell["split"] == "train" for cell in cells) or not tested:
        found.add("split_missing")
    if sites - absent - {cell["site"] for cell in tested}:
        found.add("site_not_evaluated")
    groups = {entry["id"] for entry in item["subgroups"]}
    if {cell["subgroup"] for cell in cells} - groups:
        found.add("subgroup_not_registered")
    for entry in item["subgroups"]:
        records = sum(cell["records"] for cell in tested if cell["subgroup"] == entry["id"])
        if records < entry["minimum_records"]:
            found.add("subgroup_too_small")

    one, two = ({s["name"]: s["value"] for s in arm["settings"]} for arm in item["arms"])
    if MATCHED - one.keys() or MATCHED - two.keys():
        found.add("setting_not_declared")
    differing = {name for name in one.keys() | two.keys() if one.get(name) != two.get(name)}
    if differing - set(item["factor"]):
        found.add("baseline_not_matched")
    if "objective" in differing:
        # Even as the declared factor: the endpoint would favour the arm trained on it.
        found.add("objectives_differ")
    if set(item["factor"]) - differing:
        found.add("factor_does_not_vary")
    if item["federation"]["clients_per_round"] > len(sites - absent):
        found.add("more_clients_than_sites")

    if item["approval"] is None:
        found.add("registration_not_approved")
    elif parse_time(item["approval"]["at"]) < parse_time(item["registered_at"]):
        found.add("approval_precedes_registration")
    return sorted(found)


def problems(item: Payload, *, membership: Membership | None = None, at: str | None = None) -> list[str]:
    """Assess design and, for v1.1 registrations, current membership coverage."""
    found = set(design_problems(item))
    if "membership" in item:
        report = assess(item, membership, at=at or item["registered_at"])["payload"]
        found.update(report["reasons"])
        if report["status"] == "UNKNOWN":
            found.add("membership_unassessed")
    return sorted(found)


def amendments(old: Payload, new: Payload) -> list[str]:
    """Decisive parts that differ from the registration that ``new`` replaces."""
    check(old)
    check(new)
    if new["supersedes"] != payload_digest(old):
        raise ContractError("supersedes_mismatch")
    return [key for key in DECISIVE if old.get(key) != new.get(key)]
