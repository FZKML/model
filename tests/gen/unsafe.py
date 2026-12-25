"""Synthetic Rust sources, inventories and reviews (#33)."""

from typing import Any

from fzkml_common import Record, seal
from os_assurance.unsafe_review import assess, change, inventory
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


def index(commit: str, sources: dict[str, str | bytes], cfg: list[str] = CFG, triple: str = TRIPLE) -> Record:
    files = {path: (f"{number:040x}", text if isinstance(text, bytes) else text.encode())
             for number, (path, text) in enumerate(sorted(sources.items()), 1)}
    return inventory(repository=REPOSITORY, commit=commit * 40, tree="e" * 40, files=files,
                     triple=triple, cfg=cfg, created_at=NOW)


def pair(added: str = ADDED) -> tuple[Record, Record]:
    return index("a", {"src/lib.rs": BASE}), index("b", {"src/lib.rs": BASE + added})


def review(base: Record, head: Record, /, **changes: Any) -> Record:
    diff = change(base, head)
    payload = {
        "schema_version": "1.0.0", "reviewer": "human:synthetic-reviewer", "role": "independent",
        "author": "human:synthetic-author", "base": diff["base"], "head": diff["head"],
        "target": diff["target"], "change": diff["change"], "sites": sorted([*diff["added"], *diff["removed"]]),
        "identity": "ssh_signature", "qualification": "synthetic-qualification", "verdict": "APPROVE",
        **changes,
    }
    return seal(kind="unsafe.review", subject_id="synthetic:review", payload=payload,
                purpose="synthetic_test", actor={"id": payload["reviewer"], "role": "reviewer"},
                policy_epoch=0, created_at=NOW)


def maintainer(base: Record, head: Record, /, **changes: Any) -> Record:
    return review(base, head, **{"role": "maintainer", "reviewer": "human:synthetic-maintainer",
                                 "qualification": None, **changes})


def build() -> dict[str, bytes]:
    base, head = pair()
    signed = maintainer(base, head)
    decided = assess(base, head, created_at=NOW, authors=["human:synthetic-author"],
                      reviews=[signed, review(base, head)], label=True,
                     maintainers=["human:synthetic-maintainer"])
    return {
        "valid/inventory-base.json": encode(base),
        "valid/inventory-head.json": encode(head),
        "valid/inventory-unreadable.json": encode(index("c", {"src/lib.rs": "fn broken( {"})),
        "valid/maintainer-statement.json": encode(signed),
        "valid/independent-statement.json": encode(review(base, head)),
        "valid/assessment-unverified.json": encode(decided),
        "invalid/schema_violation--reviewer-certifies-itself.json": encode(
            tampered(review(base, head), identity="self_attested")),
        "invalid/schema_violation--merged-facts.json": encode(tampered(decided, facts={"reviewed": True})),
    }
