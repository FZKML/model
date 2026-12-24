"""Synthetic index manifest (#13)."""

from support import ACTOR, NOW, copy, encode, reseal

from fzkml_common import seal
from repo_index import MemorySource
from repo_index import build as build_index


def build_record() -> dict:
    index = build_index(
        MemorySource(
            "example.invalid/synthetic/core",
            {
                "Cargo.toml": '[package]\nname = "calc"\n',
                "src/lib.rs": "pub fn bump(x: i64) -> i64 { x + 1 }\n",
                "logo.bin": b"\0",
            },
        )
    )
    repository = index.document["repository"]
    return seal(
        kind="symbol.index",
        subject_id=f"synthetic:index:{repository['commit']}",
        payload=index.manifest(),
        purpose="indexing",
        actor=ACTOR,
        policy_epoch=0,
        created_at=NOW,
        invalidated_by=["commit_changed", "extractor_changed", "selection_changed"],
    )


def build() -> dict[str, bytes]:
    record = build_record()
    short = copy(record)
    short["payload"]["repository"]["commit"] = "main"
    return {
        "valid/index-manifest.json": encode(record),
        "invalid/schema_violation--branch-instead-of-commit.json": encode(reseal(short)),
    }
