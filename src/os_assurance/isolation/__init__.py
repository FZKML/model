"""Which isolation boundaries have evidence, for one exact kernel and machine (#35). See README.md."""

import json
import re
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, sha256, verify
from os_assurance import NOT_PUBLISHED, Acceptance
from os_assurance.boot import board_problems, check, kernel_reached, machine_name, meant_to_fail

from .specification import CASES, cases_of, digest_of, specification

__all__ = ["BOUNDARIES", "CASES", "CONTROLS", "STATES", "from_serial", "matrix", "observation", "specification"]

_DATA = json.loads(Path(__file__).with_name("controls.json").read_text(encoding="utf-8"))
CONTROLS: dict[str, dict[str, Any]] = {item["control"]: item for item in _DATA["controls"]}
BOUNDARIES = ("address_space", "capability", "ipc", "interrupt", "driver", "dma", "iommu",
              "persistence", "recovery", "process_lifecycle")
_TEST = re.compile(r"fzkml-test: ktest\.([a-z0-9][a-z0-9._-]*) (pass|fail)\s*$")
# Weakest first, so a boundary is only as good as its weakest control.
STATES = ("FAILED", "UNKNOWN", "UNMEASURED", "DEMONSTRATED", "INDEPENDENTLY_VERIFIED")


def observation(
    *, control: str, cases: Collection[str], result: str, environment: str, kernel: str, machine: str,
    device_profile: str | None, evidence: str, created_at: str, stimulus: str = "none",
) -> Record:
    """Some cases of one control. ``evidence`` is the digest of the machine record they ran in."""
    spec = CONTROLS.get(control)
    if spec is None:
        raise ContractError("unknown_control")
    if not cases or set(cases) - cases_of(control):
        raise ContractError("unknown_case")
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
            "schema_version": "1.1.0", "control": control, "check": spec["check"], "result": result,
            "cases": sorted(set(cases)), "specification": digest_of(control),
            "environment": environment, "stimulus": stimulus, "kernel": kernel, "machine": machine,
            "device_profile": device_profile, "evidence": evidence,
        },
        purpose="evidence", actor={"id": "tool:isolation-map", "role": "producer"}, policy_epoch=0,
        created_at=created_at, outcome="NO_DECISION", reasons=["observation_only"],
        invalidated_by=["device_profile_changed", "kernel_changed", "machine_changed", "specification_changed"],
    )


def from_serial(run: Record, log: bytes, *, created_at: str) -> list[Record]:
    """What the kernel's own tests in one run show, case by case. Nobody has to state a result.

    The log has to be the one the machine record names. A case the OS has no test for never appears.
    """
    verify(run)
    if run["envelope"]["kind"] != "machine.evidence":
        raise ContractError("unknown_kind")
    body = run["payload"]
    check(body)
    if body["payload_class"] != "kernel" or body["environment"] == "host" or not kernel_reached(body):
        raise ContractError("kernel_not_reached")
    if sha256(log) != body["serial"]:
        raise ContractError("serial_mismatch")
    results: dict[str, set[str]] = {}
    for line in log.decode("utf-8", "replace").split("\n"):
        seen = _TEST.search(line)
        if seen:
            results.setdefault(seen[1], set()).add(seen[2])
    found = []
    for name, entry in CASES.items():
        for result, wanted in (("HELD", {"pass"}), ("VIOLATED", {"fail"})):
            cases = [item["case"] for item in entry["cases"] if item["os_test"] in results
                     and (results[item["os_test"]] == wanted if result == "HELD"
                          else wanted <= results[item["os_test"]])]
            if cases:
                found.append(observation(
                    control=name, cases=cases, result=result, environment=body["environment"],
                    kernel=body["kernel"]["built"], machine=machine_name(body), device_profile=None,
                    evidence=run["envelope"]["digest"], created_at=created_at))
    return found


def matrix(
    *, kernel: str, machine: str, environment: str, device_profile: str | None, created_at: str,
    observations: Iterable[Record] = (), runs: Iterable[Record] = (),
    specified: Record | None = None, not_run: Iterable[str] = (), boards: Mapping[str, Mapping[str, str]] | None = None,
    acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """One state per control for one exact subject.

    UNKNOWN: nothing is known. UNMEASURED: someone states the check was not run.
    ``runs`` are the machine records the observations came from. A run alone
    changes no state: booting is not isolation. ``boards`` are the measured
    machines, as for ``classify``. ``specified`` compares the OS decision records of the commit the
    kernel was built from (``specification``). Without it nothing can be shown to hold.
    """
    if environment not in ("emulator", "physical"):
        raise ContractError("host_only_execution")
    texts: dict[str, dict[str, Any]] = {}
    if specified is not None:
        verify(specified)
        if specified["envelope"]["kind"] != "isolation.specification":
            raise ContractError("unknown_kind")
        texts = {row["control"]: row for row in specified["payload"]["controls"]}
    commit = specified["payload"]["source_commit"] if specified is not None else None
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
        if set(body.get("cases", ())) - cases_of(body["control"]) or body["check"] != spec["check"] or body["stimulus"] != spec.get("stimulus", "none") \
                or (spec["physical"] and body["environment"] != "physical") \
                or (spec.get("emulator_only") and body["environment"] != "emulator"):
            raise ContractError("wrong_check")
        if spec["device"] and body["device_profile"] is None:
            raise ContractError("device_profile_required")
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
                ("observation_from_future", item["envelope"]["created_at"] > created_at),
                ("observation_predates_run", run is not None
                 and item["envelope"]["created_at"] < run["envelope"]["created_at"]),
            ) if mismatch
        }
        if source is not None and body["result"] == "HELD":
            # A troubled run cannot show that something holds. A violation seen in it still counts.
            why |= board_problems(source, boards)
            if source["termination"] != "completed" or source["tests"]["failed"]:
                why.add("run_failed")
            if source.get("source_clean") is False:
                why.add("source_not_clean")
            if meant_to_fail(source):
                why.add("negative_test")
            text = texts.get(body["control"])
            if text is None:
                why.add("specification_not_checked")
            elif text["state"] != "CURRENT" or text["specification"] != digest_of(body["control"]):
                why.add("specification_changed")
            elif source["source_commit"] != commit:
                why.add("other_source_commit")
            # Format 1.0.0 named neither the cases nor the text, so nobody can tell what it checked.
            if "cases" not in body:
                why.add("cases_not_stated")
            elif body["specification"] != digest_of(body["control"]):
                why.add("other_specification")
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
        shown = {case for item in found if item["payload"]["result"] == "HELD" for case in item["payload"]["cases"]}
        missing = cases_of(name) - shown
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
        elif found and missing:
            state = "UNKNOWN"
            reasons.add("cases_missing")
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
            "source": spec["source"], "missing": sorted(missing), "specification": digest_of(name),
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
            "schema_version": "1.1.0", "source_commit": commit,
            "kernel": kernel, "machine": machine, "environment": environment,
            "device_profile": device_profile, "controls": rows, "boundaries": boundaries,
            "trusted": sorted(trusted),
        },
        purpose="evidence", actor={"id": "tool:isolation-map", "role": "producer"}, policy_epoch=0,
        created_at=created_at,
        inputs=[*([reference("specification", specified)] if specified is not None else []),
                *(reference("observation", item) for item in used),
                *(reference("run", item) for item in ran.values())],
        outcome=outcome, reasons={f"has_{state.lower()}" for state in states},
        invalidated_by=["control_list_changed", "device_profile_changed", "kernel_changed",
                        "machine_changed", "specification_changed"],
    )
