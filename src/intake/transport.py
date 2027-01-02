"""Bounded download from a transport the caller supplies. No network code lives here."""

import hashlib
import os
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from fzkml_common import ContractError

_URL = re.compile(r"https://([a-z0-9][a-z0-9.-]*)(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~%!$&'()*+,;=:/-]*)?\Z")


@dataclass
class Response:
    status: int
    chunks: Iterable[bytes] = field(default_factory=tuple)
    location: str | None = None
    declared_length: int | None = None


class Transport(Protocol):
    def open(self, url: str, timeout_seconds: float) -> Response: ...


def check_url(url: str, allowed_hosts: list[str]) -> None:
    match = _URL.match(url)
    if not match or match.group(1) not in allowed_hosts:
        raise ContractError("destination_not_allowed")
    # Hard stop, not configuration: only the reserved .invalid domain is reachable.
    if not match.group(1).endswith(".invalid"):
        raise ContractError("real_acquisition_disabled")


def _open(transport: Transport, url: str, timeout_seconds: float) -> Response:
    with _refusing():
        return transport.open(url, timeout_seconds)


def _chunks(response: Response) -> Iterator[bytes]:
    with _refusing():
        source = iter(response.chunks)
    while True:
        with _refusing():
            try:
                chunk = next(source)
            except StopIteration:
                return
        if not isinstance(chunk, bytes):
            raise ContractError("transfer_failed")
        yield chunk


@contextmanager
def _refusing() -> Iterator[None]:
    """Turn whatever the transport raises into a stable code that quotes nothing."""
    try:
        yield
    except ContractError:
        raise
    except TimeoutError:
        raise ContractError("transfer_timeout") from None
    except Exception:
        raise ContractError("transfer_failed") from None


def download(
    transport: Transport, plan: dict[str, Any], target: Path, *,
    monotonic: Callable[[], float], still_allowed: Callable[[], None],
) -> None:
    """Stream to ``target`` and check it against the plan. Raises on any difference."""
    deadline: float = monotonic() + plan["timeout_seconds"]

    def remaining() -> float:
        left = deadline - monotonic()
        if left <= 0:
            raise ContractError("transfer_timeout")
        return left

    url = plan["origin"]
    for _ in range(plan["max_redirects"] + 1):
        check_url(url, plan["allowed_hosts"])
        still_allowed()
        response = _open(transport, url, remaining())
        if response.status not in (301, 302, 303, 307, 308):
            break
        if not response.location:
            raise ContractError("transfer_failed")
        url = response.location
    else:
        raise ContractError("too_many_redirects")
    if response.status != 200:
        raise ContractError("transfer_failed")
    if response.declared_length not in (None, plan["size"]):
        raise ContractError("size_mismatch")

    received, digest = 0, hashlib.sha256()
    limit = min(plan["size"], plan["max_bytes"])
    with target.open("xb") as output:
        for chunk in _chunks(response):
            remaining()
            still_allowed()
            received += len(chunk)
            if received > limit:
                raise ContractError("size_exceeded")
            digest.update(chunk)
            output.write(chunk)
        remaining()
        output.flush()
        os.fsync(output.fileno())
    if received != plan["size"]:
        raise ContractError("size_mismatch")
    if "sha256:" + digest.hexdigest() != plan["artifact_digest"]:
        raise ContractError("artifact_mismatch")
