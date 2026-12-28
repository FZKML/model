"""Metadata of an invented crate, the report of joining it, and defects."""

from collections.abc import Callable
from typing import Any

from support import ACTOR, NOW, copy, encode, reseal

from semantic_overlay import join
from semantic_overlay.practice import crate


def build() -> dict[str, bytes]:
    made = crate(1, target="bare", features=("fast",))
    source = made.source()
    metadata = made.record(source)
    report = join(made.static(source), [metadata], made.expected).seal(actor=ACTOR, created_at=NOW)

    def broken(record: Any, change: Callable[[Any], Any]) -> bytes:
        changed = copy(record)
        change(changed["payload"])
        return encode(reseal(changed))

    return {
        "valid/metadata.json": encode(metadata),
        "valid/report.json": encode(report),
        "invalid/schema_violation--real-compiler-output.json": broken(metadata, lambda p: p.update(origin="rustc")),
        "invalid/schema_violation--branch-as-commit.json": broken(
            metadata, lambda p: p["build"]["repository"].update(commit="main")),
        "invalid/schema_violation--no-toolchain-commit.json": broken(
            metadata, lambda p: p["build"]["toolchain"].update(commit="stable")),
        "invalid/unknown_field--compiler-message.json": broken(metadata, lambda p: p.update(messages=["text"])),
        "invalid/unknown_field--accepted.json": broken(report, lambda p: p.update(accepted=True)),
    }
