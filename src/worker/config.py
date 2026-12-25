"""Derive complete launch settings from a job, and check that a started worker matches them."""

from copy import deepcopy
from functools import cache
from typing import Any

from fzkml_common import ContractError, Record, canonical, loads, sha256, validate, verify
from fzkml_common.schema import ROOT

PROFILES = ROOT / "specs" / "worker" / "profiles.json"
SCHEMA = "worker/settings-1.0.0.json"
ENVIRONMENT = ("HOME", "LANG", "PATH", "TMPDIR")
"""The only variables a worker gets. None of them comes from the host."""

Settings = dict[str, Any]


@cache
def profiles() -> dict[str, dict[str, Any]]:
    value = loads(PROFILES.read_bytes())
    validate(value, "worker/profiles-1.0.0.json")
    found = {item["name"]: item for item in value["profiles"]}
    if len(found) != len(value["profiles"]):
        raise ContractError("duplicate_profile")
    return found


def plan(job: Record, image: dict[str, Any]) -> Settings:
    """Everything a backend must apply. Nothing in a job can loosen it."""
    verify(job)
    if job["envelope"]["kind"] != "worker.job":
        raise ContractError("wrong_record_kind")
    wanted = job["payload"]
    profile = profiles().get(wanted["profile"])
    if profile is None or wanted["command"] not in profile["commands"]:
        raise ContractError("unknown_profile")
    if wanted["image"] != image["digest"] or wanted["profile"] not in image["profiles"]:
        raise ContractError("image_mismatch")
    if any(value > profile["limits"][name] for name, value in wanted["limits"].items()):
        raise ContractError("limit_too_high")
    for listed in ("inputs", "outputs"):
        names = [item["name"] for item in wanted[listed]]
        if len(set(names)) != len(names):
            raise ContractError("duplicate_name")
    if sum(item["max_bytes"] for item in wanted["outputs"]) > wanted["limits"]["output_bytes"] or (
        len(wanted["outputs"]) > wanted["limits"]["output_files"]
    ):
        raise ContractError("limit_too_high", "outputs")
    settings = {
        "schema_version": "1.0.0",
        "image": wanted["image"],
        "command": wanted["command"],
        "boundary": profile["required_boundary"],
        "mounts": [
            *(
                {"target": f"/input/{item['name']}", "digest": item["digest"], "access": "read_only"}
                for item in wanted["inputs"]
            ),
            {"target": "/output", "digest": None, "access": "read_write"},
            {"target": "/scratch", "digest": None, "access": "read_write"},
        ],
        "network": "none",
        "devices": [],
        "host_sockets": 0,
        "environment": list(ENVIRONMENT),
        "root_filesystem": "read_only",
        "privileged": False,
        "scratch_entries": 0,
        "limits": deepcopy(wanted["limits"]),
    }
    validate(settings, SCHEMA)
    return settings


def verify_started(planned: Settings, observed: Any) -> None:
    """Refuse a worker that has anything the plan does not give it."""
    validate(observed, SCHEMA)
    mounts = {item["target"]: item for item in observed["mounts"]}
    expected = {item["target"]: item for item in planned["mounts"]}
    problems = (
        ("image_mismatch", any(observed[name] != planned[name] for name in ("image", "command"))),
        ("network_present", observed["network"] != "none"),
        ("host_socket_present", observed["host_sockets"] != 0),
        ("credentials_present", not set(observed["environment"]) <= set(planned["environment"])),
        ("unapproved_device", bool(observed["devices"])),
        ("privileged", observed["privileged"]),
        ("root_writable", observed["root_filesystem"] != "read_only"),
        ("writable_source", any(
            item["access"] != "read_only" and expected.get(target, item)["access"] == "read_only"
            for target, item in mounts.items()
        )),
        ("unexpected_mount", len(mounts) != len(observed["mounts"]) or mounts != expected),
        ("scratch_not_empty", observed["scratch_entries"] != 0),
        ("limit_not_applied", any(
            observed["limits"][name] > value for name, value in planned["limits"].items()
        )),
    )
    for code, found in problems:
        if found:
            raise ContractError(code)


def settings_digest(settings: Settings) -> str:
    return sha256(canonical(settings))
