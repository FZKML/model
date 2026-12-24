"""Throw-away directories that never outlive their run."""

import fcntl
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fzkml_common import ContractError

_MARKER = ".fzkml-workspaces"


class Workspaces:
    """Owns one directory. Everything in it may be deleted at any time."""

    def __init__(self, directory: Path, owner: str) -> None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # recover() deletes everything here, so never adopt a directory that holds something else.
        marker = directory / _MARKER
        found = marker.read_text() if marker.exists() else ""
        if not found:
            if any(path != marker for path in directory.iterdir()):
                raise ContractError("directory_not_empty")
            marker.write_text(owner)
        elif found != owner:
            raise ContractError("directory_not_ours")
        self.directory = directory

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Hold the directory. The system lets go by itself when the process dies."""
        with open(self.directory / _MARKER, "rb") as marker:
            try:
                fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ContractError("runner_busy") from None
            yield

    def create(self, name: str) -> Path:
        path = self.directory / name
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            raise ContractError("workspace_reused") from None
        return path

    def remove(self, path: Path) -> None:
        """Delete without following links, whatever permissions were left behind."""
        if path.parent != self.directory or path.name == _MARKER:
            raise ContractError("directory_not_ours")
        if path.is_dir() and not path.is_symlink():
            os.chmod(path, 0o700)
            for parent, directories, _ in os.walk(path):
                for name in directories:
                    inner = os.path.join(parent, name)
                    if not os.path.islink(inner):
                        os.chmod(inner, 0o700)
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)

    def leftovers(self) -> list[Path]:
        return sorted(path for path in self.directory.iterdir() if path.name != _MARKER)
