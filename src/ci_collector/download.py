"""Bounded HTTPS GET with redirects followed here, one at a time.

The caller names every place a request may go. The credential goes to the first one only.
"""

import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, NamedTuple
from urllib.parse import unquote, urljoin, urlsplit

from fzkml_common import ContractError

CHUNK = 1 << 16
_URL = re.compile(r"[!$%&'()*+,\-./0-9:;=?@A-Z_a-z~\[\]]{1,8192}\Z")  # no space, control, "#" or "\\"
_REDIRECT = (301, 302, 303, 307, 308)

Exchange = Callable[[str, Mapping[str, str]], tuple[Any, Iterator[bytes]]]
"""Sends one GET and follows nothing. Returns ``status`` and ``headers``, and the body in chunks.
Raises ``OSError`` when the connection fails or is too slow."""


class Reply(NamedTuple):
    status: int
    body: bytes


def _origin(url: str) -> tuple[str, int]:
    try:
        parts = urlsplit(url) if _URL.match(url) else None
        if parts and parts.scheme == "https" and parts.hostname and "@" not in parts.netloc:
            return parts.hostname, parts.port or 443
    except ValueError:
        pass
    raise ContractError("destination_refused")


def _headers(response: Any) -> dict[str, str]:
    found: dict[str, str] = {}
    for key, value in response.headers.items():
        if found.setdefault(key.lower(), value) != value and key.lower() in ("content-length", "location"):
            raise ContractError("ambiguous_response")
    return found


def _read(headers: Mapping[str, str], body: Iterable[bytes], limit: int, in_time: Callable[[], None]) -> bytes:
    stated = headers.get("content-length")
    if stated is not None and not re.fullmatch(r"[0-9]{1,18}", stated):
        raise ContractError("ambiguous_response")
    if headers.get("content-encoding", "identity") != "identity":
        raise ContractError("encoded_response")  # The limit would count other bytes than the caller gets.
    if stated is not None and int(stated) > limit:
        raise ContractError("too_large")
    data = bytearray()
    for chunk in body:
        data += chunk
        if len(data) > limit:
            raise ContractError("too_large")
        in_time()
    if stated is not None and len(data) > int(stated):
        raise ContractError("ambiguous_response")
    if stated is not None and len(data) < int(stated):
        raise ConnectionError
    return bytes(data)


def fetch(
    exchange: Exchange, url: str, *, limit: int, destinations: Iterable[str], token: str | None = None,
    headers: Mapping[str, str] | None = None, redirects: int = 5, seconds: float = 60, attempts: int = 3,
    clock: Callable[[], float] = time.monotonic,
) -> Reply:
    """The whole answer, or ``ContractError``. Never part of one.

    ``destinations`` are origins such as ``https://api.github.com``, compared by host and port.
    ``token`` and ``headers`` go to the origin of ``url`` and are dropped for good at the first
    redirect elsewhere. Each attempt reads at most ``limit`` bytes and one chunk. Only a broken
    connection is tried again, from the first byte, and ``seconds`` covers all attempts.
    """
    allowed = {_origin(item) for item in destinations}
    end = clock() + seconds

    def in_time() -> None:
        if clock() > end:
            raise ContractError("download_timeout")

    def attempt() -> Reply:
        here, own = url, True
        for _ in range(redirects + 1):
            if _origin(here) not in allowed:
                raise ContractError("destination_refused")
            own = own and _origin(here) == _origin(url)
            if token and not own and token in unquote(here):
                raise ContractError("credential_in_url")
            in_time()
            sent = {**(headers or {}), **({"Authorization": f"Bearer {token}"} if token else {})} if own else {}
            response, body = exchange(here, {**sent, "Accept-Encoding": "identity"})
            try:
                found = _headers(response)
                if response.status not in _REDIRECT:
                    return Reply(response.status, _read(found, body, limit, in_time))
                if not _URL.match(found.get("location", "")):
                    raise ContractError("redirect_refused")
                try:
                    here = urljoin(here, found["location"])
                except ValueError:
                    raise ContractError("destination_refused") from None
            finally:
                getattr(body, "close", lambda: None)()
        raise ContractError("redirect_refused")

    for _ in range(attempts):
        in_time()
        try:
            return attempt()
        except OSError:
            continue
    raise ContractError("download_interrupted")


class _Body:
    """Chunks as they arrive. Closable before the first one is read, unlike a generator."""

    def __init__(self, response: Any) -> None:
        self.response = response

    def __iter__(self) -> "_Body":
        return self

    def __next__(self) -> bytes:
        try:
            data: bytes = self.response.read1(CHUNK)
        except Exception as error:  # http.client has its own errors for a cut connection.
            raise error if isinstance(error, OSError) else ConnectionError() from error
        if not data:
            raise StopIteration
        return data

    def close(self) -> None:
        self.response.close()


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


class HttpsExchange:
    """One real GET with certificate checks. ``timeout`` limits each wait for the network."""

    def __init__(self, timeout: float = 20) -> None:
        self.timeout = timeout
        self.opener = urllib.request.build_opener(_Stay)

    def __call__(self, url: str, headers: Mapping[str, str]) -> tuple[Any, Iterator[bytes]]:
        _origin(url)  # urllib would also open http, ftp and file.
        request = urllib.request.Request(url, headers={"User-Agent": "ci-collector", **headers})
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:  # An answer all the same: 302, 404 and so on.
            response = error
        except OSError:
            raise
        except Exception as error:
            raise ConnectionError from error
        return response, _Body(response)
