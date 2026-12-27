"""A disposable copy of one commit, and the exact change made in it.

The copy holds the files of the base commit and no history. Git's own data sits beside the
files, not in them, so whoever edits the files cannot reach git's settings.
"""

import os
import stat
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from broker.scope import normal
from fzkml_common import ContractError, sha256

from .git import check_source, git

MAX_FILES = 200
MAX_DIFF_BYTES = 1 << 20
MAX_ENTRIES = 200_000
# Give every file back byte for byte, whatever the repository's own attributes say.
_ATTRIBUTES = "* -text -ident -filter !eol !working-tree-encoding\n"
_KINDS = {"A": "added", "M": "modified", "D": "deleted"}
_LOCKS = {"cargo.lock", "go.sum", "package-lock.json", "poetry.lock", "requirements.txt", "uv.lock", "yarn.lock"}
_MANIFESTS = {"cargo.toml", "go.mod", "package.json", "pyproject.toml", "requirements.in", "rust-toolchain.toml"}


@dataclass(frozen=True)
class File:
    path: str
    change: str
    old_blob: str | None
    new_blob: str | None


@dataclass(frozen=True)
class Change:
    base_tree: str
    new_tree: str
    files: tuple[File, ...]
    diff: bytes

    @property
    def digest(self) -> str:
        return sha256(self.diff)

    @property
    def paths(self) -> list[str]:
        return [item.path for item in self.files]


def _text(output: bytes) -> str:
    return output.decode("ascii").strip()


def checkout(source: Path, base_sha: str, workspace: Path) -> None:
    """Fill ``workspace`` with ``files/`` and ``git/`` for exactly this commit."""
    check_source(source)
    if _text(git(source, "cat-file", "-t", base_sha)) != "commit":
        raise ContractError("unknown_base")
    objects = [base_sha.encode()]
    listing = git(source, "rev-list", "--objects", f"{base_sha}^{{tree}}")
    objects += [line.split(b" ", 1)[0] for line in listing.splitlines()]
    pack = git(source, "pack-objects", "--stdout", "-q", data=b"\n".join(objects) + b"\n")
    files, store = workspace / "files", workspace / "git"
    files.mkdir(mode=0o700)
    object_format = "sha256" if len(base_sha) == 64 else "sha1"
    git(workspace, "init", "-q", "--bare", f"--object-format={object_format}", "--template=", str(store))
    (store / "info").mkdir(exist_ok=True)
    (store / "info" / "attributes").write_text(_ATTRIBUTES)
    (store / "shallow").write_text(base_sha + "\n")
    # index-pack hashes every object again, so a damaged source cannot pass for this commit.
    git(store, "index-pack", "--stdin", "--strict", data=pack)
    git(store, "update-ref", "--no-deref", "HEAD", base_sha)
    git(store, "read-tree", base_sha, work_tree=files)
    git(store, "checkout-index", "--all", work_tree=files)
    if capture(workspace, base_sha).files:
        raise ContractError("dirty_base")


def _entries(files: Path) -> set[str]:
    """Every file, by path. Anything that is not a plain file or directory is refused."""
    found: set[str] = set()
    for parent, directories, names in os.walk(files, onerror=_unreadable):
        for name in (*directories, *names):
            full = Path(parent, name)
            path = full.relative_to(files).as_posix()
            about = os.lstat(full)
            if stat.S_ISLNK(about.st_mode):
                raise ContractError("link_escape")
            if name.casefold() == ".git":
                raise ContractError("implicit_change", "nested repository")
            if stat.S_ISREG(about.st_mode):
                if about.st_nlink != 1:
                    raise ContractError("link_escape")
                found.add(path)
            elif not stat.S_ISDIR(about.st_mode):
                raise ContractError("implicit_change", "special file")
            if len(found) > MAX_ENTRIES:
                raise ContractError("too_many_files")
    return found


def _unreadable(_: OSError) -> None:
    raise ContractError("implicit_change", "unreadable directory")


def capture(workspace: Path, base_sha: str) -> Change:
    """Compare the files with the base commit. The caller must have stopped whoever edits them."""
    files, store = workspace / "files", workspace / "git"
    present = _entries(files)
    git(store, "read-tree", base_sha, work_tree=files)
    git(store, "add", "--all", work_tree=files)
    known = set(os.fsdecode(git(store, "ls-files", "-z", work_tree=files)).split("\0")) - {""}
    # Git leaves ignored files out. A proposal must not depend on something it does not show.
    if present != known:
        raise ContractError("implicit_change", "ignored file")
    base = _text(git(store, "rev-parse", f"{base_sha}^{{tree}}"))
    new = _text(git(store, "write-tree", work_tree=files))
    raw = git(store, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--full-index", base, new)
    fields = raw.split(b"\0")[:-1]
    changed = []
    for about, name in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, old, new_blob, status = about.decode("ascii").lstrip(":").split(" ")
        modes = {old_mode, new_mode} - {"000000"}
        if not modes <= {"100644", "100755"}:
            raise ContractError("link_escape", "mode")
        if len(modes) != 1 or (status == "A" and new_mode != "100644"):
            raise ContractError("mode_change")
        try:
            path = name.decode("utf-8")
        except UnicodeDecodeError:
            raise ContractError("path_escape") from None
        changed.append(File(
            normal(path), _KINDS[status], None if status == "A" else old, None if status == "D" else new_blob,
        ))
    if len(changed) > MAX_FILES:
        raise ContractError("too_many_files")
    _check_collisions(present, [item.path for item in changed if item.change == "added"])
    diff = git(
        store, "diff-tree", "-p", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
        "--no-textconv", "--no-color", "--unified=3", "--inter-hunk-context=0", "--diff-algorithm=myers",
        "--src-prefix=a/", "--dst-prefix=b/", base, new,
    )
    if len(diff) > MAX_DIFF_BYTES:
        raise ContractError("diff_too_large")
    return Change(base, new, tuple(sorted(changed, key=lambda item: item.path)), diff)


def _check_collisions(present: set[str], added: list[str]) -> None:
    """Refuse a new name that some file systems cannot tell from an existing one."""
    if not added:
        return
    spellings: dict[str, set[str]] = {}
    for name in {part for path in present for part in _prefixes(path)}:
        spellings.setdefault(unicodedata.normalize("NFKC", name).casefold(), set()).add(name)
    for path in added:
        for name in _prefixes(path):
            if len(spellings[unicodedata.normalize("NFKC", name).casefold()]) > 1:
                raise ContractError("path_escape", "collision")


def _prefixes(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]


def is_dependency(path: str) -> bool:
    return path.rsplit("/", 1)[-1].lower() in _LOCKS | _MANIFESTS


def dependency_digest(workspace: Path, tree: str) -> str:
    """Digest over every dependency manifest and lock file in a tree."""
    listing = git(workspace / "git", "ls-tree", "-r", "-z", "--full-tree", tree)
    chosen = [
        entry for entry in listing.split(b"\0")
        if is_dependency(os.fsdecode(entry.rsplit(b"\t", 1)[-1]))
    ]
    return sha256(b"\0".join(chosen))


def replay(source: Path, base_sha: str, diff: bytes, expected: dict[str, str]) -> None:
    """Apply a diff to a fresh copy, then undo it. Both trees must come out as recorded.

    Needs only the proposal, its diff and the source, so someone else can run it.
    """
    if sha256(diff) != expected["diff"]:
        raise ContractError("replay_mismatch", "diff")
    with tempfile.TemporaryDirectory(prefix="fzkml-replay-") as directory:
        workspace = Path(directory)
        checkout(source, base_sha, workspace)
        files, store = workspace / "files", workspace / "git"
        for direction, tree in (((), expected["new_tree"]), (("--reverse",), expected["base_tree"])):
            git(
                store, "apply", "--index", "--binary", "--whitespace=nowarn", *direction,
                work_tree=files, data=diff,
            )
            if _text(git(store, "write-tree", work_tree=files)) != tree:
                raise ContractError("replay_mismatch", "tree")
