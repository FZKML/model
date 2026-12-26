"""Synthetic Rust sources, inventories and reviews (#33)."""

import hashlib
from collections.abc import Mapping
from typing import Any

from fzkml_common import Record, seal
from os_assurance.unsafe_review import assess, change, context, inventory, standing
from support import NOW, encode

from .machine import tampered

REPOSITORY = "github.com/fzkml/synthetic"
CFG = ['target_arch="x86_64"', 'target_os="none"']
TRIPLE = "x86_64-unknown-none"
BASE = """\
//! Synthetic.
pub fn read(p: *const u8) -> u8 {
    // SAFETY: synthetic.
    unsafe { p.read() }
}
"""
ADDED = """
/// Synthetic.
///
/// # Safety
/// The caller owns the port.
pub unsafe fn mask() {
    unsafe { core::arch::asm!("cli") }
}

#[cfg(target_arch = "aarch64")]
unsafe fn other_arch() {}
"""


MANIFEST = """\
[package]
name = "synthetic"
version = "0.0.0"

[features]
fast = []
"""
ALL = ["abi", "aliasing", "alignment", "caller", "concurrency", "dma", "initialization", "interrupts",
       "lifetime", "ordering", "panic"]
Files = dict[str, tuple[str, bytes]]
_FILES: dict[str, Files] = {}


def files(sources: Mapping[str, str | bytes]) -> Files:
    data = {path: text if isinstance(text, bytes) else text.encode() for path, text in sources.items()}
    return {path: (hashlib.sha1(item).hexdigest(), item) for path, item in data.items()}


def index(commit: str, sources: Mapping[str, str | bytes], cfg: list[str] = CFG, triple: str = TRIPLE) -> Record:
    found = files({"Cargo.toml": MANIFEST, **sources})
    record = inventory(repository=REPOSITORY, commit=commit * 40, tree="e" * 40, files=found,
                       triple=triple, cfg=cfg, created_at=NOW)
    _FILES[record["envelope"]["digest"]] = found
    return record


def built(head: Record, **changes: Any) -> Record:
    """The context of an inventory made by ``index``."""
    options: dict[str, Any] = {"profile": "release", "features": {"synthetic": []}, "created_at": NOW}
    return context(head, _FILES[head["envelope"]["digest"]], **{**options, **changes})


def pair(added: str = ADDED) -> tuple[Record, Record]:
    return index("a", {"src/lib.rs": BASE}), index("b", {"src/lib.rs": BASE + added})


def review(base: Record, head: Record, /, **changes: Any) -> Record:
    diff = change(base, head)
    payload = {
        "schema_version": "1.1.0", "reviewer": "human:synthetic-reviewer", "role": "independent",
        "author": "human:synthetic-author", "base": diff["base"], "head": diff["head"],
        "target": diff["target"], "change": diff["change"], "sites": sorted([*diff["added"], *diff["removed"]]),
        "identity": "ssh_signature", "qualification": "synthetic-qualification", "verdict": "APPROVE",
        "context": changes.get("context") or built(head)["envelope"]["digest"],
        "scope": {"name": "every question the scanner raises", "obligations": ALL}, **changes,
    }
    return seal(kind="unsafe.review", subject_id="synthetic:review", payload=payload,
                purpose="synthetic_test", actor={"id": payload["reviewer"], "role": "reviewer"},
                policy_epoch=0, created_at=NOW)


def maintainer(base: Record, head: Record, /, **changes: Any) -> Record:
    return review(base, head, **{"role": "maintainer", "reviewer": "human:synthetic-maintainer",
                                 "qualification": None, **changes})


def unscoped(base: Record, head: Record, /, **changes: Any) -> Record:
    """A statement in the first format, which names neither a build nor a scope."""
    body = review(base, head, **changes)["payload"]
    del body["context"], body["scope"]
    return seal(kind="unsafe.review", subject_id="synthetic:review", payload={**body, "schema_version": "1.0.0"},
                purpose="synthetic_test", actor={"id": body["reviewer"], "role": "reviewer"},
                policy_epoch=0, created_at=NOW)


def build() -> dict[str, bytes]:
    base, head = pair()
    signed = maintainer(base, head)
    decided = assess(base, head, created_at=NOW, authors=["human:synthetic-author"],
                      reviews=[signed, review(base, head)], label=True,
                     maintainers=["human:synthetic-maintainer"], context=built(head))
    later = index("c", {"src/lib.rs": BASE + ADDED, "src/other.rs": "pub fn safe() {}"})
    statement = review(base, head)
    return {
        "valid/inventory-base.json": encode(base),
        "valid/inventory-head.json": encode(head),
        "valid/inventory-unreadable.json": encode(index("c", {"src/lib.rs": "fn broken( {"})),
        "valid/maintainer-statement.json": encode(signed),
        "valid/independent-statement.json": encode(review(base, head)),
        "valid/independent-statement-without-scope.json": encode(unscoped(base, head)),
        "valid/context.json": encode(built(head)),
        "valid/context-incomplete.json": encode(built(head, features={})),
        "valid/standing-applies.json": encode(
            standing(statement, (head, built(head)), (head, built(head)), created_at=NOW)),
        "valid/standing-lapsed.json": encode(
            standing(statement, (head, built(head)), (later, built(later)), created_at=NOW)),
        "invalid/schema_violation--standing-without-a-cause.json": encode(tampered(
            standing(statement, (head, built(head)), (later, built(later)), created_at=NOW),
            lapsed=[{"site": "src/lib.rs#a", "causes": []}])),
        "valid/assessment-unverified.json": encode(decided),
        "invalid/schema_violation--reviewer-certifies-itself.json": encode(
            tampered(review(base, head), identity="self_attested")),
        "invalid/schema_violation--merged-facts.json": encode(tampered(decided, facts={"reviewed": True})),
    }
