"""Which isolation boundaries have evidence, for one exact kernel and machine (#35). See README.md."""

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, verify
from os_assurance import NOT_PUBLISHED, Acceptance
from os_assurance.boot import board_problems, check, kernel_reached, machine_name

__all__ = ["BOUNDARIES", "CONTROLS", "STATES", "matrix", "observation"]

_DATA = json.loads(Path(__file__).with_name("controls.json").read_text(encoding="utf-8"))
CONTROLS: dict[str, dict[str, Any]] = {item["control"]: item for item in _DATA["controls"]}
BOUNDARIES = ("address_space", "capability", "ipc", "interrupt", "driver", "dma", "iommu",
              "persistence", "recovery", "process_lifecycle")
# Weakest first, so a boundary is only as good as its weakest control.
STATES = ("FAILED", "UNKNOWN", "UNMEASURED", "DEMONSTRATED", "INDEPENDENTLY_VERIFIED")


def observation(
    *, control: str, result: str, environment: str, kernel: str, machine: str,
    device_profile: str | None, evidence: str, created_at: str, stimulus: str = "none",
) -> Record:
    """One check of one control. ``evidence`` is the digest of the machine record it ran in."""
    spec = CONTROLS.get(control)
    if spec is None:
        raise ContractError("unknown_control")
    if environment == "host":
        raise ContractError("host_only_execution")
    if spec["physical"] and environment != "physical":
        raise ContractError("physical_evidence_required")
    if spec.get("emulator_only") and environment != "emulator":
        raise ContractError("emulator_check_on_hardware")
    if stimulus != spec.get("stimulus", "none"):
        # Stopping an emulator is not a power cut, and a clean run is neither.
        raise ContractError("wrong_stimulus")
    if spec["device"] and device_profile is None:
        raise ContractError("device_profile_required")
    return seal(
        kind="isolation.observation", subject_id=f"isolation:{control}:{machine}:{evidence[7:]}",
        payload={
            "schema_version": "1.0.0", "control": control, "check": spec["check"], "result": result,
            "environment": environment, "stimulus": stimulus, "kernel": kernel, "machine": machine,
            "device_profile": device_profile, "evidence": evidence,
        },
        purpose="evidence", actor={"id": "tool:isolation-map", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION", reasons=["observation_only"],
        invalidated_by=["device_profile_changed", "kernel_changed", "machine_changed"],
    )


def matrix(
    *, kernel: str, machine: str, environment: str, device_profile: str | None, created_at: str,
    observations: Iterable[Record] = (), runs: Iterable[Record] = (),
    not_run: Iterable[str] = (), boards: Mapping[str, Mapping[str, str]] | None = None,
    acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """One state per control for one exact subject.

    UNKNOWN: nothing is known. UNMEASURED: someone states the check was not run.
    ``runs`` are the machine records the observations came from. A run alone
    changes no state: booting is not isolation. ``boards`` are the measured
    machines, as for ``classify``.
    """
    if environment not in ("emulator", "physical"):
        raise ContractError("host_only_execution")
    used: list[Record] = []
    unconfirmed: set[str] = set()
    by_control: dict[str, list[Record]] = {name: [] for name in CONTROLS}
    ran: dict[str, Record] = {}
    for item in runs:
        verify(item)
        if item["envelope"]["kind"] != "machine.evidence":
            raise ContractError("unknown_kind")
        check(item["payload"])
        ran[item["envelope"]["digest"]] = item
    stale: dict[str, set[str]] = {name: set() for name in CONTROLS}
    for item in observations:
        verify(item)
        if item["envelope"]["kind"] != "isolation.observation":
            raise ContractError("unknown_kind")
        body = item["payload"]
        spec = CONTROLS.get(body["control"])
        if spec is None:
            raise ContractError("unknown_control")
        if body["check"] != spec["check"] or body["stimulus"] != spec.get("stimulus", "none") \
                or (spec["physical"] and body["environment"] != "physical"):
            raise ContractError("wrong_check")
        used.append(item)
        run = ran.get(body["evidence"])
        source = run["payload"] if run else None
        why = {
            name for name, mismatch in (
                ("run_not_supplied", source is None),
                ("run_does_not_match", source is not None and (
                    source["payload_class"] != "kernel" or source["environment"] != body["environment"]
                    or source["kernel"]["built"] != body["kernel"]
                    or machine_name(source) != body["machine"])),
                ("kernel_not_reached", source is not None and not kernel_reached(source)),
                ("other_kernel", body["kernel"] != kernel),
                ("other_machine", body["machine"] != machine),
                ("other_environment", body["environment"] != environment),
                ("device_profile_changed", spec["device"] and body["device_profile"] != device_profile),
            ) if mismatch
        }
        if source is not None and body["result"] == "HELD":
            # A troubled run cannot show that something holds. A violation seen in it still counts.
            why |= board_problems(source, boards)
            if source["termination"] != "completed" or source["tests"]["failed"]:
                why.add("run_failed")
        if why:
            stale[body["control"]] |= why
            if body["result"] == "VIOLATED" and (body["kernel"], body["machine"], body["environment"]) \
                    == (kernel, machine, environment) and "device_profile_changed" not in why:
                unconfirmed.add(body["control"])
        else:
            by_control[body["control"]].append(item)
    skipped = set(not_run)
    if skipped - set(CONTROLS):
        raise ContractError("unknown_control")

    rows = []
    for name, spec in CONTROLS.items():
        if spec.get("emulator_only") and environment != "emulator":
            continue
        found = by_control[name]
        reasons = set(stale[name])
        if found and name in skipped:
            raise ContractError("contradictory_observation")
        if any(item["payload"]["result"] == "VIOLATED" for item in found):
            state = "FAILED"
            reasons.add("violation_observed")
        elif name in unconfirmed:
            # Its run is missing or does not fit, so it proves nothing. It still stops a pass.
            state = "UNKNOWN"
            reasons.add("violation_unconfirmed")
        elif found and all(acceptance.accepts(item) for item in found):
            state = "INDEPENDENTLY_VERIFIED"
            reasons.add("independently_accepted")
        elif found:
            state = "DEMONSTRATED"
            reasons.add("producer_result_only")
        elif name in skipped:
            state = "UNMEASURED"
            reasons.add("check_not_run")
        else:
            state = "UNKNOWN"
            reasons.add("only_a_boot" if ran else "no_observation")
        rows.append({
            "control": name, "boundary": spec["boundary"], "state": state, "reasons": sorted(reasons),
            "observations": sorted({item["envelope"]["digest"] for item in found}),
            "source": spec["source"],
        })
    boundaries = [
        {"boundary": name, "state": min(
            (row["state"] for row in rows if row["boundary"] == name), key=STATES.index)}
        for name in BOUNDARIES
    ]
    held: Mapping[str, str] = {row["control"]: row["state"] for row in rows}
    trusted = {"cpu", "firmware", "kernel", "loader", "management_controllers"}
    blocked = "stray_dma_blocked_physical" if environment == "physical" else "stray_dma_blocked_emulated"
    # ADR 0002: until stray DMA is shown to be blocked here, DMA drivers and devices are trusted.
    if held[blocked] != "INDEPENDENTLY_VERIFIED":
        trusted |= {"dma_devices", "dma_drivers"}
    states = {row["state"] for row in rows}
    outcome = "FAIL" if "FAILED" in states else "PASS" if states == {"INDEPENDENTLY_VERIFIED"} else "NO_DECISION"
    return seal(
        kind="isolation.matrix", subject_id=f"isolation:{kernel[7:]}:{machine}",
        payload={
            "schema_version": "1.0.0", "kernel": kernel, "machine": machine, "environment": environment,
            "device_profile": device_profile, "controls": rows, "boundaries": boundaries,
            "trusted": sorted(trusted),
        },
        purpose="evidence", actor={"id": "tool:isolation-map", "role": "producer"}, policy_epoch=0,
        created_at=created_at,
        inputs=[*(reference("observation", item) for item in used),
                *(reference("run", item) for item in ran.values())],
        outcome=outcome, reasons={f"has_{state.lower()}" for state in states},
        invalidated_by=["control_list_changed", "device_profile_changed", "kernel_changed",
                        "machine_changed"],
    )
