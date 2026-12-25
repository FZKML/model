"""Strict JSON reading and canonical bytes.

Canonical bytes are RFC 8785 (JCS) restricted to integers in the interoperable
range. Floats are refused, so no number formatting rule is needed.
"""

import hashlib
import json
import re
from typing import Any

from .errors import ContractError

MAX_BYTES = 1 << 20
MAX_DEPTH = 32
MAX_INTEGER = (1 << 53) - 1

ENVELOPE_DOMAIN = b"fzkml.envelope.v1\n"
PAYLOAD_DOMAIN = b"fzkml.payload.v1\n"

_INTEGER = re.compile(r"(?:0|-?[1-9][0-9]{0,15})\Z")


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("duplicate_key")
        result[key] = value
    return result


def _integer(text: str) -> int:
    if not _INTEGER.match(text) or abs(int(text)) > MAX_INTEGER:
        raise ContractError("unsupported_number")
    return int(text)


def _refuse_number(_: str) -> Any:
    raise ContractError("unsupported_number")


def loads(data: bytes) -> Any:
    """Parse untrusted bytes, refusing everything two parsers could read differently."""
    if len(data) > MAX_BYTES:
        raise ContractError("too_large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ContractError("not_utf8") from None
    try:
        value = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_int=_integer,
            parse_float=_refuse_number,
            parse_constant=_refuse_number,
        )
    except ContractError:
        raise
    except RecursionError:
        raise ContractError("too_deep") from None
    except ValueError:  # includes a byte order mark and trailing data
        raise ContractError("malformed_json") from None
    check(value)
    return value


def check(value: Any, depth: int = 0) -> None:
    """Refuse any value outside the canonical data model."""
    if depth >= MAX_DEPTH and isinstance(value, (list, dict)):
        raise ContractError("too_deep")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if abs(value) > MAX_INTEGER:
            raise ContractError("unsupported_number")
    elif isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ContractError("lone_surrogate") from None
    elif isinstance(value, list):
        for item in value:
            check(item, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ContractError("unsupported_type")
            check(key, depth + 1)
            check(item, depth + 1)
    elif isinstance(value, float):
        raise ContractError("unsupported_number")
    else:
        raise ContractError("unsupported_type")


def _sorted(value: Any) -> Any:
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: key.encode("utf-16-be"))
        return {key: _sorted(value[key]) for key in keys}
    if isinstance(value, list):
        return [_sorted(item) for item in value]
    return value


def canonical(value: Any) -> bytes:
    check(value)
    return json.dumps(
        _sorted(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha256(data: bytes) -> str:
    """Digest of raw artifact bytes, with no domain prefix."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def payload_digest(payload: dict[str, Any]) -> str:
    return sha256(PAYLOAD_DOMAIN + canonical(payload))


def envelope_digest(envelope: dict[str, Any]) -> str:
    """Digest of the envelope without its own ``digest`` field."""
    body = {key: value for key, value in envelope.items() if key != "digest"}
    return sha256(ENVELOPE_DOMAIN + canonical(body))
