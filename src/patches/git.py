"""Run git so that nothing in a repository or on the host can change what it does."""

import re
import subprocess
from pathlib import Path

from fzkml_common import ContractError

_OPTIONS = {
    "core.hooksPath": "/dev/null", "core.fsmonitor": "false", "core.attributesFile": "/dev/null",
    "core.excludesFile": "/dev/null", "core.autocrlf": "false", "core.symlinks": "false",
    "core.fileMode": "true", "core.quotePath": "true", "protocol.allow": "never", "gc.auto": "0",
    "maintenance.auto": "false", "safe.directory": "*",
}
_ENVIRONMENT = {
    "PATH": "/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin", "HOME": "/nonexistent", "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ATTR_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
    "GIT_OPTIONAL_LOCKS": "0",
}
# Settings that make git start another program, or read settings from somewhere else.
_EXECUTES = re.compile(
    r"(?i)(alias|credential|diff|difftool|filter|include|includeif|merge|mergetool|pager|url)\..*"
    r"|core\.(askpass|attributesfile|editor|fsmonitor|gitproxy|hookspath|pager|sshcommand|worktree)"
    r"|extensions\.(partialclone|worktreeconfig)|protocol\..*|remote\..*\.(partialclonefilter|promisor|uploadpack|vcs)|uploadpack\.packobjectshook|.*\.(command|program|textconv)\Z"
)
TIMEOUT_SECONDS = 60


def git(directory: Path, *arguments: str, work_tree: Path | None = None, data: bytes = b"") -> bytes:
    """Run git on the repository at ``directory`` and return its output, or raise ``git_failed``."""
    options = [part for name, value in _OPTIONS.items() for part in ("-c", f"{name}={value}")]
    where = ["--git-dir", str(directory), "--work-tree", str(work_tree)] if work_tree else ["-C", str(directory)]
    try:
        done = subprocess.run(
            ["git", *options, *where, *arguments], input=data, capture_output=True, env=_ENVIRONMENT,
            cwd=work_tree or directory, timeout=TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ContractError("git_failed") from None
    if done.returncode != 0:
        raise ContractError("git_failed", arguments[0])
    return done.stdout


def check_source(source: Path) -> None:
    """Refuse a source repository that could run code, or that has uncommitted changes."""
    names = git(source, "config", "--local", "--list", "--name-only", "-z").decode("utf-8", "replace")
    if any(_EXECUTES.match(name) for name in names.split("\0") if name):
        raise ContractError("unsafe_configuration")
    if git(source, "rev-parse", "--is-bare-repository").strip() == b"true":
        return
    # A submodule has settings of its own, and git status would obey them.
    if any(entry.startswith(b"160000 ") for entry in git(source, "ls-files", "-s", "-z").split(b"\0")):
        raise ContractError("link_escape", "submodule")
    if git(source, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=all"):
        raise ContractError("dirty_base")
