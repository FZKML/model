"""Read-only access to GitHub's REST metadata."""

import json
import re
import subprocess
from collections.abc import Mapping
from typing import Any, NamedTuple, Protocol

from fzkml_common import ContractError

API_VERSION = "2022-11-28"

_REPO = r"repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
# Metadata only. Logs, artifact archives and every write endpoint are absent on purpose.
_ALLOWED = re.compile(
    _REPO + r"(?:"
    r"|/actions/runs/\d+(?:/attempts/\d+(?:/jobs)?|/artifacts)?"
    r"|/commits/[0-9a-f]{40}/check-runs"
    r"|/contents/(?:\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml|rust-toolchain\.toml)"
    r"|/branches/[A-Za-z0-9_.-]+/protection|/rules/branches/[A-Za-z0-9_.-]+"
    r")\Z"
)


class Response(NamedTuple):
    """``status`` is 0 when no answer arrived."""

    status: int
    body: Any


class Transport(Protocol):
    def get(self, path: str, params: Mapping[str, str]) -> Response: ...


def require_metadata(path: str) -> None:
    if ".." in path or not _ALLOWED.match(path):
        raise ContractError("endpoint_not_allowed")


class GhTransport:
    """GitHub through the ``gh`` command line, GET only. Credentials stay in ``gh``."""

    def __init__(self, timeout: int = 60) -> None:
        self.timeout = timeout

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        require_metadata(path)
        command = ["gh", "api", "--method", "GET", "--include",
                   "-H", f"X-GitHub-Api-Version: {API_VERSION}", path]
        for key, value in sorted(params.items()):
            command += ["-f", f"{key}={value}"]
        try:
            done = subprocess.run(command, capture_output=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return Response(0, None)
        head, _, body = done.stdout.replace(b"\r\n", b"\n").partition(b"\n\n")
        status = re.match(rb"HTTP/[0-9.]+ (\d{3})", head)
        if not status:
            return Response(0, None)
        try:
            return Response(int(status[1]), json.loads(body))
        except ValueError:
            return Response(0, None)
