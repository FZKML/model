"""Read-only access to GitHub's REST metadata."""

import json
import re
from collections.abc import Mapping
from typing import Any, NamedTuple, Protocol
from urllib.parse import urlencode

from fzkml_common import ContractError

from .download import Exchange, HttpsExchange, fetch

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


class HttpsTransport:
    """GitHub's REST API over HTTPS, GET only.

    Never follows a redirect: a receipt must be about the repository that was asked for, and a
    renamed one answers with a redirect. An answer above ``limit`` bytes is refused, not cut.
    """

    origin = "https://api.github.com"

    def __init__(
        self, token: str | None = None, *, exchange: Exchange | None = None, limit: int = 8 << 20,
        seconds: float = 60,
    ) -> None:
        self._token = token
        self.exchange, self.limit, self.seconds = exchange or HttpsExchange(), limit, seconds

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        require_metadata(path)
        query = f"?{urlencode(sorted(params.items()))}" if params else ""
        try:
            status, body = fetch(
                self.exchange, f"{self.origin}/{path}{query}", token=self._token, limit=self.limit,
                destinations=[self.origin], redirects=0, seconds=self.seconds,
                headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION},
            )
        except ContractError as error:
            if error.code in ("download_interrupted", "download_timeout"):
                return Response(0, None)
            raise
        try:
            return Response(status, json.loads(body))
        except (RecursionError, ValueError):
            return Response(0, None)
