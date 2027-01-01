"""Paths that decide who may do what, or how work is checked."""

import unicodedata

from broker import overlap

_TREES = (
    ".circleci", ".claude", ".devcontainer", ".git", ".github", ".gitlab-ci.yml", ".husky",
    ".pre-commit-config.yaml", ".vscode", "DCO", "LICENSE",
)
OWN_REPOSITORY = {
    "github.com/fzkml/model": (
        "docs/adr", "docs/architecture", "docs/contracts", "docs/review", "docs/security", "requirements.in", "requirements.txt", "schemas", "specs", "tools",
        *(f"src/{name}" for name in (
            "broker", "eval_isolation", "fzkml_common", "gateway", "intake", "model_manifest",
            "observability", "parsing", "patches", "policy", "recovery", "remote_evidence", "reviewer",
            "source_identity", "task_pipeline", "trust_boundary", "verifier", "worker",
        )),
    ),
}
"""An agent working on this repository could otherwise edit the controls that bind it."""
# These act on the directory they are in, wherever that is.
_NAMES = {
    ".claude", ".envrc", ".gitattributes", ".gitconfig", ".gitignore", ".gitmodules", ".mcp.json", "agents.md", "claude.local.md", "claude.md",
    "codeowners", "conftest.py", "security.md", "sitecustomize.py", "usercustomize.py",
}


def is_protected(path: str, more: tuple[str, ...] = ()) -> bool:
    """``more`` adds paths for one repository. Nothing can remove one from this list."""
    parts = [unicodedata.normalize("NFKC", part).casefold() for part in path.split("/")]
    return bool(_NAMES & set(parts)) or any(overlap(path, tree) for tree in (*_TREES, *more))
