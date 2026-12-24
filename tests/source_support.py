"""Synthetic source identities. No name here refers to a real project."""

from typing import Any

from fzkml_common import Record
from source_identity import git_object_id, make_identity

T0 = "2030-01-01T00:00:00Z"
OBSERVER = {"id": "worker:observer", "role": "observer"}


def identity(
    type: str, locator: dict[str, Any], revision: str, content: bytes | None,
    owner: str = "org:alpha", ecosystem: str = "synthetic", at: str = T0,
    purpose: str = "retrieval", policy_epoch: int = 0,
) -> Record:
    return make_identity(
        type=type, ecosystem=ecosystem, owner=owner, locator=locator, revision=revision,
        content=content, actor=OBSERVER, purpose=purpose, observed_at=at, policy_epoch=policy_epoch,
    )


def subject(record: Record) -> str:
    return str(record["envelope"]["subject"]["id"])


def repository(owner: str = "org:alpha", number: str = "1001") -> Record:
    return identity("repository", {"host": "git.invalid", "repository_id": number}, f"id:{number}", None, owner)


def git(kind: str, content: bytes, repo: Record, at: str = T0) -> Record:
    locator = {"repository": subject(repo), "object_format": "sha1"}
    return identity(
        f"git_{kind}", locator, git_object_id(kind, content), content, repo["payload"]["owner"], at=at
    )


def artifact(
    content: bytes, name: str = "bundle", revision: str = "r1", owner: str = "org:alpha",
    artifact_class: str = "other", **more: Any,
) -> Record:
    locator = {"name": name, "artifact_class": artifact_class}
    return identity("acquired_artifact", locator, revision, content, owner, **more)


def member(container: Record, path: str, content: bytes) -> Record:
    return identity(
        "archive_member", {"container": subject(container), "path": path},
        container["payload"]["artifact"]["digest"], content, container["payload"]["owner"],
    )


def commit_content(tree: str, message: str) -> bytes:
    person = "Synthetic <synthetic@example.invalid> 1893456000 +0000"
    return f"tree {tree}\nauthor {person}\ncommitter {person}\n\n{message}\n".encode()
