"""A synthetic environment, a rerun protocol over it, and invented runs. Nothing was built."""

from support import copy, digest

from fzkml_common import payload_digest

REPOSITORY = "example.invalid/synthetic/build"
PIN = {"version": "1.2.3", "digest": digest("1")}


def manifest(**changes: object) -> dict:
    return {
        "schema_version": "1.0.0",
        "repositories": [{
            "repository": REPOSITORY, "commit": "a" * 40, "tree": "b" * 40, "clean": True,
            "toolchains": [{"id": "synthetic-compiler", "version": "1.0", "digest": digest("2")}],
            "locks": [{"path": "synthetic.lock", "digest": digest("3")}],
        }],
        "dependencies": [
            {"repository": REPOSITORY, "name": "synthetic-library", "locked": PIN, "observed": PIN}
        ],
        "flags": ["--release"], "target": {"triple": "synthetic-one", "cpu": "generic", "features": []},
        "runtime": {"version": "1.0", "digest": digest("4")}, "image": {"version": "1.0", "digest": digest("5")},
        "hardware": {"class": "synthetic-small", "accelerator": None},
        "randomness": [{"purpose": "shuffle", "seed": 0}],
        "inputs": [{"id": "synthetic:input", "digest": digest("6"), "split": {"name": "whole", "digest": digest("7")}}],
        "command": ["synthetic-build"], **changes,
    }


def other_target() -> dict:
    return manifest(target={"triple": "synthetic-two", "cpu": "generic", "features": []})


def protocol(of: dict | None = None, *, tolerance: tuple[int, int] | None = None, **changes: object) -> dict:
    """Byte reproduction, or with a tolerance the agreement of values across targets."""
    crossing = tolerance is not None
    return {
        "schema_version": "1.0.0", "synthetic": True,
        "question": "semantic_equivalence" if crossing else "byte_reproduction",
        "manifest": payload_digest(of or manifest()),
        "registered_at": "2030-01-01T00:00:00Z", "expires_at": "2030-07-01T00:00:00Z",
        "outputs": [{
            "name": "result", "expected": None, "rule": "absolute_tolerance" if crossing else "exact_bytes",
            "tolerance": {"numerator": tolerance[0], "denominator": tolerance[1]} if tolerance else None,
        }],
        "approval": {"approver": "synthetic:approver", "at": "2030-01-01T06:00:00Z", "record": digest("8")},
        "allowed_differences": ["target"] if crossing else [],
        "approved_dependencies": [{"name": "synthetic-library", **PIN}],
        "plan": [
            {"slot": "clean-1", "operator": "first", "maximum_attempts": 2},
            {"slot": "clean-2", "operator": "first", "maximum_attempts": 1},
            {"slot": "rerun", "operator": "second", "maximum_attempts": 1},
        ],
        "withheld": ["build_artifacts", "expected_outputs", "first_run_results"],
        "preservation": [
            {"role": role, "digest": digest("9"), "keep_until": "2031-01-01T00:00:00Z", "custodian": "synthetic:custodian"}
            for role in ("source", "locks", "toolchain", "image", "inputs", "outputs", "protocol")
        ],
        **changes,
    }


def run(of: dict, slot: str, on: dict | None = None, **changes: object) -> dict:
    return {
        "schema_version": "1.0.0", "synthetic": True, "protocol": payload_digest(of),
        "manifest": payload_digest(on or manifest()), "slot": slot, "attempt": 1,
        "operator": "synthetic:second" if slot == "rerun" else "synthetic:first",
        "started_at": "2030-01-01T12:00:00Z", "finished_at": "2030-01-01T13:00:00Z",
        "clean_start": True, "received": [], "status": "completed", "failure": None,
        "outputs": [{"name": "result", "digest": digest("a"), "values": [10, 20]}], **changes,
    }


def runs(of: dict, on: dict | None = None, **rerun: object) -> list[dict]:
    """Two clean runs in the registered environment and one by the second operator."""
    return copy([run(of, "clean-1"), run(of, "clean-2"), run(of, "rerun", on, **rerun)])


def failed(of: dict, slot: str, **changes: object) -> dict:
    return run(of, slot, status="failed", failure="synthetic_failure", outputs=[], **changes)
