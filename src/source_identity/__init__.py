"""Immutable identity for repositories, revisions and artifacts (#8)."""

from .identity import (
    expect_identity, git_object_id, identity_id, make_identity, verify_identity,
)
from .paths import check_members, member_path
from .registry import Registry
from .resolution import Resolutions

__all__ = [
    "Registry", "Resolutions", "check_members", "expect_identity", "git_object_id", "identity_id",
    "make_identity", "member_path", "verify_identity",
]
