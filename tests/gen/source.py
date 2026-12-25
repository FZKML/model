"""Identity vectors for Git, exports, papers, toolchains, models and nested members."""

from fzkml_common import Ledger
from source_identity import Registry
from source_support import artifact, commit_content, git, identity, member, repository, subject
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    repo = repository()
    blob = git("blob", b"synthetic\n", repo)
    entry = b"100644 a.txt\0" + bytes.fromhex(blob["payload"]["revision"])
    tree = git("tree", entry, repo)
    commit = git("commit", commit_content(tree["payload"]["revision"], "synthetic"), repo)
    outer = artifact(b"synthetic outer archive")
    inner = member(outer, "nested/inner.zip", b"synthetic inner archive")

    def document(rendition: str, media_type: str, content: bytes) -> bytes:
        return encode(identity(
            "document_revision",
            {"provider": "drive", "document_id": "synthetic-doc", "rendition": rendition,
             "media_type": media_type}, "rev-7", content, ecosystem="drive",
        ))

    registry = Registry(Ledger())
    registry.observe(repo, origin="https://git.invalid/alpha", audience="public")
    seen = registry.observe(
        commit, origin="https://git.invalid/alpha", audience="public", requested_ref="refs/tags/v1"
    )

    def broken(field: str, value: object) -> bytes:
        record = copy(blob)
        record["payload"][field] = value
        return encode(reseal(record))

    bad = "invalid/schema_violation--"
    return {
        "valid/repository.json": encode(repo),
        "valid/git-blob.json": encode(blob),
        "valid/git-tree.json": encode(tree),
        "valid/git-commit.json": encode(commit),
        "valid/package-version.json": encode(identity(
            "package_version", {"name": "synthetic-pkg", "filename": "synthetic_pkg-1.0-py3-none-any.whl"},
            "1.0", b"synthetic wheel", ecosystem="pypi",
        )),
        "valid/document-native.json": document("native", "application/vnd.synthetic", b"native"),
        "valid/document-export.json": document("export", "application/pdf", b"export"),
        "valid/paper.json": encode(artifact(b"paper", "paper-1", "v2", artifact_class="paper")),
        "valid/toolchain.json": encode(artifact(b"tool", "cc", "9.9.9", artifact_class="toolchain")),
        "valid/model.json": encode(artifact(b"weights", "tiny", "r1", artifact_class="model")),
        "valid/nested-member.json": encode(member(inner, "deep/file.txt", b"leaf")),
        "valid/occurrence.json": encode(seen),
        bad + "commit-named-by-tag.json": broken("revision", "v1.0"),
        bad + "blob-without-bytes.json": broken("artifact", None),
        bad + "locator-of-another-type.json": broken("locator", {"name": "x", "filename": "x"}),
        "invalid/unknown_field--trusted-flag.json": broken("trusted", True),
        bad + "filename-only.json": broken("locator", {"filename": subject(repo)}),
    }
