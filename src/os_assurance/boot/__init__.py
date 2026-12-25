"""What a recorded build or boot shows, and what it does not (#34). See README.md."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, validate, verify
from os_assurance import NOT_PUBLISHED, Acceptance, verdict

__all__ = ["LEVELS", "MILESTONES", "applies_to", "board_problems", "check", "classify",
           "from_os_record", "kernel_reached", "machine_name", "meant_to_fail", "record", "same_kernel",
           "went_wrong"]

# The order a good boot prints them, from tools/ci/milestones.py in fzkml-os.
MILESTONES = (
    "firmware_handoff", "loader_banner", "kernel_digest", "entering_kernel", "kernel_banner",
    "nx_enabled", "frame_allocator", "kernel_page_tables", "guarded_stack", "interrupt_controller",
    "test_summary",
)
LEVELS = (
    "HOST_COMPILATION", "TARGET_LINKING", "STUB_EXECUTION", "EMULATOR_BOOT", "KERNEL_ENTRY",
    "FUNCTIONAL_MILESTONES", "PHYSICAL_OBSERVATION",
)
_ALWAYS_EXCLUDED = ("isolation", "other_firmware", "other_images", "other_machines", "security")
_EMULATORS = re.compile(
    r"amazon ec2|bhyve|bochs|compute engine|digitalocean|firecracker|hyper-v|hyperv|innotek|kvm"
    r"|openstack|ovmf|parallels|qemu|seabios|tianocore|vbox|virtual|vmware|\bxen\b"
)


def check(body: Mapping[str, Any]) -> None:
    """Refuse a payload that contradicts itself. An intact envelope does not show that."""
    where, stage, payload = body["environment"], body["stage"], body["payload_class"]
    ran = stage == "executed"
    if (body["emulator"] is not None) != (where == "emulator" and ran):
        raise ContractError("environment_mismatch", "emulator")
    if (body["board"] is not None) != (where == "physical"):
        raise ContractError("environment_mismatch", "board")
    if where == "physical":
        board = body["board"]
        firmware = body["firmware"]
        text = " ".join(str(value) for value in (*board.values(), *body["harness"].values())).lower()
        # An emulator that is entered as a board is still an emulator.
        if _EMULATORS.search(text) or firmware is None or firmware["family"] != "vendor":
            raise ContractError("emulator_as_physical")
        if firmware["revision"] != board["firmware_revision"]:
            raise ContractError("firmware_mismatch")
    if where != "host" and not ran:
        raise ContractError("environment_mismatch", "stage")
    if payload == "host_tool" and where != "host":
        raise ContractError("environment_mismatch", "payload_class")
    if ran and where != "host" and (body["image"] is None or body["firmware"] is None
                                    or body["serial"] is None):
        raise ContractError("unbound_run")
    if ran != (body["termination"] is not None):
        raise ContractError("environment_mismatch", "termination")
    image, kernel = body["image"], body["kernel"]
    if image is not None and image["manifest"] != image["observed"]:
        raise ContractError("image_digest_conflict")
    if kernel is not None and any(
        kernel[key] not in (None, kernel["built"]) for key in ("image", "loader")
    ):
        raise ContractError("kernel_digest_conflict")
    reached = body["milestones"]
    if reached and (not ran or where == "host"):
        raise ContractError("milestone_without_boot")
    order = [MILESTONES.index(name) for name in reached]
    if len(set(order)) != len(order):
        # A second banner means the machine went round again.
        raise ContractError("milestone_repeated")
    if order != sorted(order):
        raise ContractError("milestone_out_of_order")
    if ran and where != "host" and kernel is not None and kernel["loader"] is not None \
            and "kernel_digest" not in reached:
        # The loader prints the digest at that milestone. There is no other way to have seen it.
        raise ContractError("kernel_digest_not_observed")
    if payload == "test_stub" and (kernel is not None or any(
        name in reached for name in MILESTONES[MILESTONES.index("kernel_digest"):]
    )):
        raise ContractError("stub_as_kernel")
    if payload == "kernel" and kernel is None:
        raise ContractError("unbound_run")
    # The kernel can also run one named test, which prints a result but no summary. Format 1.0.0 did not
    # know that. Such a run still does not reach the summary milestone.
    alone = body["schema_version"] != "1.0.0" and "kernel_banner" in reached
    if "test_summary" not in reached and where != "host" and any(body["tests"].values()) and not alone:
        raise ContractError("tests_without_summary")


def record(body: Mapping[str, Any], *, created_at: str, subject: str) -> Record:
    """Seal one observation. Partial and failed runs are kept, contradictory ones refused."""
    payload = {"schema_version": "1.0.0", **body}
    if payload["schema_version"] not in ("1.0.0", "1.1.0"):
        raise ContractError("unsupported_version")
    validate(payload, f"machine/evidence-{payload['schema_version']}.json")
    check(payload)
    return seal(
        kind="machine.evidence", subject_id=subject, payload=payload, purpose="evidence",
        actor={"id": "tool:machine-evidence", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION", reasons=["observation_only"],
        invalidated_by=["firmware_changed", "image_changed", "kernel_changed", "machine_changed"],
    )


def from_os_record(
    source: Mapping[str, Any], *, kernel_built: str | None, milestones: Iterable[str],
    image_manifest: str, target: str,
) -> dict[str, Any]:
    """Project an fzkml-os ``evidence-v1`` record. Paths, command lines and messages are dropped.

    The record holds no milestones and names no expected image, so the caller
    supplies them from the serial check and the image manifest.
    """
    try:
        if source["schema_version"] not in ("1.0.0", "1.1.0"):
            raise ContractError("unsupported_version")
        if source["record_kind"] not in ("emulator", "physical") \
                or source["payload"] not in ("kernel", "test-stub") \
                or source["outcome"] not in ("pass", "fail", "timeout", "error"):
            raise ContractError("malformed_metadata")
        files = {item["role"]: "sha256:" + item["sha256"] for item in source["artifacts"]}
        machine, firmware = source["machine"], source["firmware"]
        physical = source["record_kind"] == "physical"
        stub = source["payload"] == "test-stub"
        kernel = files.get("kernel")
        if source["outcome"] == "timeout" or source["exit"]["timed_out"]:
            ended = "timeout"
        elif source["panic"]["detected"]:
            ended = "panic"
        else:
            ended = "completed" if source["outcome"] == "pass" else "error"
        family = str(firmware["name"]).lower()
        digests = [item["sha256"] for item in firmware["files"] if item["role"] in ("code", "bios")]
        outcomes = [item["outcome"] for item in source["tests"]]
        observed = files.get("disk-image") or files.get("efi-app")
        if observed is None:
            raise ContractError("unbound_run")
        expected = source["expected_outcome"]
        clean, pinned = source["source_tree_clean"], firmware["pinned"]
        if expected not in ("pass", "fail", "timeout", "error"):
            raise ContractError("malformed_metadata")
        return {
            "schema_version": "1.1.0", "source_clean": clean, "pinned": pinned,
            "expected_failure": expected != "pass",
            "environment": "physical" if physical else "emulator",
            "payload_class": "test_stub" if stub else "kernel",
            "stage": "executed",
            "source_commit": source["source_revision"],
            "target": target,
            "image": {"manifest": image_manifest, "observed": observed},
            "kernel": None if stub or kernel_built is None
            else {"built": kernel_built, "image": kernel, "loader": None},
            "loader": None,
            "firmware": {
                "family": family if family in ("ovmf", "seabios") else "vendor",
                "revision": machine["firmware_revision"] if physical else firmware["version"],
                "digest": "sha256:" + digests[0] if digests else None,
            },
            "emulator": None if physical else {
                "name": machine["emulator"], "version": machine["emulator_version"],
                "machine_type": machine["machine_type"], "accelerator": machine["accel"],
            },
            "board": {
                **{key: machine[key] for key in ("machine_id", "vendor", "model", "firmware_revision",
                                                 "operator", "procedure")},
                "provenance": None,
            } if physical else None,
            "harness": {"name": source["environment"]["harness"],
                        "version": source["environment"]["harness_version"]},
            "serial": "sha256:" + source["serial"]["sha256"],
            "milestones": list(milestones),
            "termination": ended,
            "tests": {"passed": outcomes.count("pass"),
                      "failed": sum(item not in ("pass", "skip") for item in outcomes)},
        }
    except (KeyError, TypeError, AttributeError):
        raise ContractError("malformed_metadata") from None


def meant_to_fail(body: Mapping[str, Any]) -> bool:
    """A test that feeds the kernel something bad. That it stopped is the good result, and no boot."""
    return bool(body.get("expected_failure", False))


def went_wrong(body: Mapping[str, Any]) -> bool:
    return not meant_to_fail(body) and (body["tests"]["failed"] > 0 or body["termination"] == "panic")


def kernel_reached(body: Mapping[str, Any]) -> bool:
    """The kernel itself printed something. A check inside the guest cannot have run before that."""
    return body["payload_class"] == "kernel" and "kernel_banner" in body["milestones"]


def board_problems(body: Mapping[str, Any], boards: Mapping[str, Mapping[str, str]] | None) -> set[str]:
    """Why a physical record does not show which machine it ran on. Empty for other records."""
    board = body["board"]
    if board is None:
        return set()
    found = set()
    measured = (boards or {}).get(board["machine_id"])
    if measured is None:
        found.add("board_not_measured")
    elif any(measured.get(key) != board[key] for key in ("vendor", "model", "firmware_revision")):
        found.add("wrong_machine")
    if board["provenance"] is None:
        found.add("provenance_missing")
    return found


def machine_name(body: Mapping[str, Any]) -> str | None:
    """The board's id, or the emulated machine. None for host work."""
    if body["board"]:
        return str(body["board"]["machine_id"])
    emulator = body["emulator"]
    return f"{emulator['name']}:{emulator['machine_type']}:{emulator['accelerator']}" if emulator else None


def _level(body: Mapping[str, Any]) -> str | None:
    if body["stage"] == "compiled" or body["payload_class"] == "host_tool":
        return "HOST_COMPILATION"
    if body["stage"] == "linked":
        return "TARGET_LINKING"
    if body["environment"] == "host":
        return "HOST_COMPILATION"  # a host tool that ran is still only host evidence
    if body["payload_class"] == "test_stub":
        return "STUB_EXECUTION"
    if body["environment"] == "physical":
        return "PHYSICAL_OBSERVATION" if kernel_reached(body) else None
    reached = tuple(body["milestones"])
    if reached == MILESTONES and body["termination"] == "completed" \
            and body["tests"]["passed"] and not body["tests"]["failed"]:
        return "FUNCTIONAL_MILESTONES"
    if reached[:5] == MILESTONES[:5]:
        return "KERNEL_ENTRY"
    return "EMULATOR_BOOT" if reached[:1] == MILESTONES[:1] else None


def classify(
    evidence: Record, *, created_at: str, claimed: str | None = None,
    boards: Mapping[str, Mapping[str, str]] | None = None, acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """Name the level one record reaches and what it leaves open.

    ``boards`` holds the measured machines: id to vendor, model and
    firmware_revision. A board that is chosen but not measured is not in it.
    """
    verify(evidence)
    if evidence["envelope"]["kind"] != "machine.evidence":
        raise ContractError("unknown_kind")
    body = evidence["payload"]
    check(body)
    if claimed is not None and claimed not in LEVELS:
        raise ContractError("unknown_level")
    level = _level(body)
    reasons: set[str] = set()
    overclaim = False
    if claimed is not None and claimed != level:
        # Physical is another kind of evidence, not a higher step on the emulator's ladder.
        overclaim = level is None or claimed == "PHYSICAL_OBSERVATION" \
            or level == "PHYSICAL_OBSERVATION" or LEVELS.index(claimed) > LEVELS.index(level)
        if overclaim:
            reasons.add("claim_exceeds_evidence")
    if level is None:
        reasons.add("kernel_not_observed" if body["environment"] == "physical" else "no_milestone_observed")
    if body["termination"] not in (None, "completed"):
        reasons.add(f"run_ended_in_{body['termination']}")
    if body["tests"]["failed"]:
        reasons.add("tests_failed")
    # Records in format 1.0.0 do not say. What is not known does not count against them here; the
    # dossier, which speaks about one commit, does ask.
    if body.get("source_clean") is False:
        reasons.add("source_not_clean")
    if body.get("pinned") is False:
        reasons.add("firmware_not_pinned")
    if meant_to_fail(body):
        reasons.add("negative_test")
    reasons |= board_problems(body, boards)
    if body["board"] is not None:
        if tuple(body["milestones"]) != MILESTONES:
            reasons.add("milestones_incomplete")
        if not body["tests"]["passed"]:
            reasons.add("no_test_passed")
    kernel = body["kernel"]
    if body["stage"] == "executed" and body["payload_class"] == "kernel" and kernel["loader"] is None:
        reasons.add("loader_digest_not_observed")
    accepted = verdict(evidence, acceptance)
    if accepted != "OBTAINED":
        reasons.add("independent_acceptance_missing")
    failed = went_wrong(body)
    missing = [name for name in MILESTONES if name not in body["milestones"]]
    exclusions = {*_ALWAYS_EXCLUDED}
    if body["environment"] != "physical":
        exclusions.add("physical_hardware")
    if body["payload_class"] == "test_stub":
        exclusions.add("kernel_behaviour")
    if level in ("HOST_COMPILATION", "TARGET_LINKING"):
        exclusions.add("execution_on_target")
    if level in ("EMULATOR_BOOT", "KERNEL_ENTRY"):
        exclusions.add("kernel_function")
    return seal(
        kind="machine.classification", subject_id=evidence["envelope"]["subject"]["id"],
        payload={
            "schema_version": "1.0.0", "evidence": evidence["envelope"]["digest"], "level": level,
            "claimed": claimed, "environment": body["environment"],
            "machine": machine_name(body),
            "firmware": body["firmware"] and body["firmware"]["revision"],
            "kernel": kernel and kernel["built"], "image": body["image"] and body["image"]["observed"],
            "reached": body["milestones"],
            "next_missing": missing[0] if missing and body["stage"] == "executed"
            and body["environment"] != "host" else None,
            "exclusions": sorted(exclusions), "independent_acceptance": accepted,
        },
        purpose="evidence", actor={"id": "tool:machine-evidence", "role": "producer"}, policy_epoch=0,
        created_at=created_at, inputs=[reference("evidence", evidence)],
        outcome="FAIL" if failed or overclaim else "NO_DECISION" if reasons else "PASS",
        reasons=reasons or {"level_accepted"},
        invalidated_by=["firmware_changed", "image_changed", "kernel_changed", "machine_changed"],
    )


def applies_to(classification: Record, *, machine: str, firmware: str, kernel: str) -> bool:
    """A result belongs to its own machine, firmware revision and kernel. Nothing inherits it."""
    verify(classification)
    if classification["envelope"]["kind"] != "machine.classification":
        raise ContractError("unknown_kind")
    body = classification["payload"]
    return (body["machine"], body["firmware"], body["kernel"]) == (machine, firmware, kernel)


def same_kernel(uefi: Record, bios: Record) -> dict[str, Any]:
    """Compare two boots of one kernel over different firmware families."""
    for item in (uefi, bios):
        verify(item)
        if item["envelope"]["kind"] != "machine.evidence":
            raise ContractError("unknown_kind")
        check(item["payload"])
    a, b = uefi["payload"], bios["payload"]
    if a["kernel"] is None or b["kernel"] is None:
        raise ContractError("stub_as_kernel")
    if "host" in (a["environment"], b["environment"]):
        raise ContractError("host_only_execution")
    if a["firmware"]["family"] == b["firmware"]["family"]:
        raise ContractError("same_firmware_path")
    seen = [item["kernel"]["loader"] for item in (a, b)]
    return {
        "same_kernel": None if None in seen else seen[0] == seen[1],
        "same_image": a["image"]["observed"] == b["image"]["observed"],
        "same_environment": a["environment"] == b["environment"],
        "reached": [len(a["milestones"]), len(b["milestones"])],
    }
