"""Eight separate questions about one kernel build, and which records answer each.

A run on other firmware, of another kernel or for another target answers none of them.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, Record, reference, seal, verify
from os_assurance import NOT_PUBLISHED, Acceptance

from . import MILESTONES, board_problems, check, kernel_reached, meant_to_fail, went_wrong

AXES = ("compilation", "hosted_tests", "emulator_boot", "boot_milestones", "firmware_configuration",
        "hardware_identity", "native_workload", "physical_observation")
_ANSWERED = ("OBSERVED", "ACCEPTED")
_PATHS = ("ovmf", "seabios")


def _outdated(
    body: Mapping[str, Any], commit: str, kernel: str, target: str, firmware: Mapping[str, Mapping[str, str]],
    boards: Mapping[str, Mapping[str, str]] | None,
) -> set[str]:
    """Why a record says nothing about this build."""
    tool = body["payload_class"] == "host_tool"
    why = {
        name for name, wrong in (
            ("kernel_revision_changed", body["source_commit"] != commit),
            ("target_mismatch", not tool and body["target"] != target),
            ("kernel_digest_changed", body["kernel"] is not None and body["kernel"]["built"] != kernel),
            ("not_a_kernel", body["payload_class"] == "test_stub"),
            ("source_not_clean", body.get("source_clean") is False),
            ("source_state_unknown", body.get("source_clean") is None),
            ("firmware_not_pinned", body.get("pinned") is False),
            ("negative_test", meant_to_fail(body)),
        ) if wrong
    }
    if body["environment"] == "emulator":
        used, now = body["firmware"], firmware.get(body["firmware"]["family"])
        if now is None:
            why.add("firmware_not_expected")
        elif used["digest"] is None:
            why.add("firmware_digest_missing")
        elif (used["revision"], used["digest"]) != (now["revision"], now["digest"]):
            why.add("firmware_stale")
    if body["environment"] == "physical":
        measured = (boards or {}).get(body["board"]["machine_id"])
        # The board is known, but was updated since this run.
        if measured is not None and measured.get("firmware_revision") != body["firmware"]["revision"]:
            why.add("firmware_stale")
    return why


def _whole(body: Mapping[str, Any]) -> bool:
    return (tuple(body["milestones"]) == MILESTONES and body["termination"] == "completed"
            and body["tests"]["passed"] > 0 and not body["tests"]["failed"])


def dossier(
    *, source_commit: str, kernel: str, target: str, firmware: Mapping[str, Mapping[str, str]],
    created_at: str, evidence: Iterable[Record] = (), workloads: Iterable[Record] = (),
    boards: Mapping[str, Mapping[str, str]] | None = None, acceptance: Acceptance = NOT_PUBLISHED,
) -> Record:
    """Answer each question from the records that are about exactly this build.

    ``firmware`` is what the emulator is pinned to today: family to revision and digest. ``boards``
    are the measured machines, as for ``classify``. ``workloads`` are ``native.run`` records (#36).
    """
    if set(firmware) - set(_PATHS):
        raise ContractError("unknown_firmware_path")
    good: dict[str, dict[str, Record]] = {axis: {} for axis in AXES}
    bad: dict[str, set[str]] = {axis: set() for axis in AXES}
    notes: dict[str, set[str]] = {axis: set() for axis in AXES}
    late: dict[str, bool] = dict.fromkeys(AXES, False)
    excluded: dict[str, set[str]] = {}
    counted: dict[str, Record] = {}
    used: dict[str, Record] = {}

    def show(axis: str, record: Record) -> None:
        good[axis][record["envelope"]["digest"]] = record

    for record in evidence:
        verify(record)
        if record["envelope"]["kind"] != "machine.evidence":
            raise ContractError("unknown_kind")
        body, name = record["payload"], record["envelope"]["digest"]
        check(body)
        used[name] = record
        where = body["environment"]
        about = {
            "host": ("compilation",) if body["stage"] != "executed" else ("hosted_tests",),
            "emulator": ("emulator_boot", "boot_milestones", "firmware_configuration"),
            "physical": ("hardware_identity", "physical_observation"),
        }[where]
        why = _outdated(body, source_commit, kernel, target, firmware, boards)
        if why:
            excluded[name] = why
            if why == {"kernel_digest_changed"}:
                # One clean commit gave two kernels, so the commit does not name the kernel.
                bad["compilation"].add(name)
                notes["compilation"].add("kernel_not_reproduced")
            for axis in about:
                late[axis] = True
            continue
        counted[name] = record
        if went_wrong(body):
            axis = {"host": "hosted_tests", "emulator": "boot_milestones"}.get(where, "physical_observation")
            bad[axis].add(name)
            notes[axis].add("tests_failed" if body["tests"]["failed"] else "run_ended_in_panic")
        if where == "host":
            if body["stage"] != "executed":
                if body["payload_class"] != "kernel":
                    notes["compilation"].add("not_the_kernel")
                else:
                    show("compilation", record)
            elif body["tests"]["passed"] and not body["tests"]["failed"] and body["termination"] == "completed":
                show("hosted_tests", record)
            else:
                notes["hosted_tests"].add("no_test_passed")
        elif where == "emulator":
            show("firmware_configuration", record)
            if body.get("pinned") is None:
                notes["firmware_configuration"].add("pin_state_unknown")
            if kernel_reached(body):
                show("emulator_boot", record)
            else:
                notes["emulator_boot"].add("kernel_not_observed")
            if _whole(body):
                show("boot_milestones", record)
            else:
                notes["boot_milestones"].add("milestones_incomplete")
        else:
            problems = board_problems(body, boards)
            notes["hardware_identity"] |= problems
            if not problems:
                show("hardware_identity", record)
            if problems or not kernel_reached(body):
                notes["physical_observation"].add("board_not_established" if problems else "kernel_not_observed")
            elif not went_wrong(body):
                show("physical_observation", record)
                if not _whole(body):
                    notes["physical_observation"].add("milestones_incomplete")
    if good["compilation"] and not any(
        item["payload"]["stage"] == "linked" for item in good["compilation"].values()
    ):
        notes["compilation"].add("linking_not_shown")
    paths = {item["payload"]["firmware"]["family"] for item in good["firmware_configuration"].values()}
    notes["firmware_configuration"] |= {f"{path}_path_not_shown" for path in firmware if path not in paths}
    for record in workloads:
        verify(record)
        if record["envelope"]["kind"] != "native.run":
            raise ContractError("unknown_kind")
        body, name = record["payload"], record["envelope"]["digest"]
        used[name] = record
        run = counted.get(body["machine_evidence"] or "")
        why = set()
        if body["role"] != "native" or run is None or not kernel_reached(run["payload"]):
            why.add("hosted_result" if body["role"] != "native" else "run_not_counted")
        else:
            observed = run["payload"]
            why |= board_problems(observed, boards)
            if body["environment"] != observed["environment"]:
                why.add("environment_mismatch")
            if body["backend"]["target"] != target:
                why.add("target_mismatch")
            if observed["termination"] != "completed" or observed["tests"]["failed"]:
                why.add("run_failed")
        if why:
            excluded[name] = why
            late["native_workload"] = True
        elif body["outcome"] not in ("ACCEPTED", "COMPUTED", "REJECTED"):  # Later formats may add others.
            bad["native_workload"].add(name)
            notes["native_workload"].add("workload_did_not_finish")
        else:
            show("native_workload", record)

    rows = []
    for axis in AXES:
        shown = good[axis]
        if bad[axis]:
            state = "CONFLICTING" if shown.keys() - bad[axis] else "FAILED"
        elif shown:
            state = "ACCEPTED" if all(acceptance.accepts(item) for item in shown.values()) else "OBSERVED"
        else:
            state = "STALE" if late[axis] else "ABSENT"
        rows.append({"axis": axis, "state": state, "reasons": sorted(notes[axis]),
                     "evidence": sorted({*shown, *bad[axis]})})
    states = {row["state"] for row in rows}
    return seal(
        kind="machine.dossier", subject_id=f"machine:{kernel[7:]}:{target}",
        payload={
            "schema_version": "1.0.0", "source_commit": source_commit, "kernel": kernel, "target": target,
            "firmware": [{"family": path, "revision": item["revision"], "digest": item["digest"]}
                         for path, item in sorted(firmware.items())],
            "axes": rows,
            "excluded": [{"evidence": name, "reasons": sorted(why)} for name, why in sorted(excluded.items())],
        },
        purpose="evidence", actor={"id": "tool:machine-evidence", "role": "producer"}, policy_epoch=0,
        created_at=created_at, inputs=[reference("evidence", used[name]) for name in sorted(used)],
        outcome="FAIL" if "FAILED" in states else "PASS" if states == {"ACCEPTED"} else "NO_DECISION",
        reasons={f"has_{state.lower()}" for state in states},
        invalidated_by=["firmware_changed", "kernel_changed", "machine_changed", "source_commit_changed",
                        "target_changed"],
    )


def require(record: Record, axis: str, *, source_commit: str, kernel: str, target: str) -> None:
    """Refuse a claim that this dossier does not answer, or answers for another build."""
    verify(record)
    if record["envelope"]["kind"] != "machine.dossier":
        raise ContractError("unknown_kind")
    if axis not in AXES:
        raise ContractError("unknown_axis")
    body = record["payload"]
    for value, stated, code in (
        (source_commit, body["source_commit"], "kernel_revision_changed"),
        (kernel, body["kernel"], "kernel_digest_changed"), (target, body["target"], "target_mismatch"),
    ):
        if value != stated:
            raise ContractError(code)
    if next(row["state"] for row in body["axes"] if row["axis"] == axis) not in _ANSWERED:
        raise ContractError("claim_exceeds_evidence")
