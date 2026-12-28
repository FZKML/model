"""Offline JSON Schema 2020-12 validation against the schemas in this repository."""

import re
from collections.abc import Iterator
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker, ValidationError, validators
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource

from .canonical import loads
from .errors import ContractError

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "schemas"
BASE = "https://github.com/FZKML/model/schemas/"

_KIND = re.compile(r"([a-z][a-z0-9_]{0,31})\.([a-z][a-z0-9_]{0,47})\Z")
_VERSION = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\Z")
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")

_formats = FormatChecker(formats=())


@_formats.checks("date-time")
def _is_timestamp(value: object) -> bool:
    if not isinstance(value, str):
        return True
    try:
        parse_time(value)
    except ContractError:
        return False
    return True


def parse_time(value: str) -> datetime:
    """Parse the one accepted timestamp form: ``YYYY-MM-DDTHH:MM:SSZ``."""
    if not _TIME.match(value):
        raise ContractError("malformed_timestamp")
    try:
        return datetime.strptime(value[:-1] + "+0000", "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        raise ContractError("malformed_timestamp") from None


def _pattern(_: Any, pattern: str, value: Any, __: Any) -> Iterator[ValidationError]:
    # Python's "$" also matches before a trailing newline. ECMA-262 and Rust do not.
    if isinstance(value, str):
        strict = pattern[:-1] + r"\Z" if pattern.endswith("$") else pattern
        if not re.search(strict, value):
            yield ValidationError("pattern")


_Validator = validators.extend(Draft202012Validator, {"pattern": _pattern})


def _offline(uri: str) -> Resource[Any]:
    raise NoSuchResource(ref=uri)


@cache
def _load(root: Path) -> tuple[dict[str, Any], Registry[Any]]:
    found: dict[str, Any] = {}
    for path in sorted(root.rglob("*.json")):
        schema = loads(path.read_bytes())
        relative = path.relative_to(root).as_posix()
        if schema.get("$id") != BASE + relative:
            raise ContractError("schema_id_mismatch", relative)
        found[relative] = schema
    registry: Registry[Any] = Registry(retrieve=_offline)  # type: ignore[call-arg]
    # Crawled once here. Otherwise every validation indexes all schemas again.
    return found, registry.with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in found.values()
    ).crawl()


def schemas(root: Path = SCHEMAS) -> dict[str, Any]:
    return _load(root)[0]


@cache
def _validator(name: str, root: Path) -> Any:
    """One validator for each schema. It holds no state from the values it checked."""
    found, registry = _load(root)
    if name not in found:
        raise ContractError("unknown_schema")
    return _Validator(found[name], registry=registry, format_checker=_formats)


def _code(error: ValidationError) -> str:
    if error.validator in ("additionalProperties", "unevaluatedProperties"):
        return "unknown_field"
    if error.validator == "format" and error.validator_value == "date-time":
        return "malformed_timestamp"
    return "schema_violation"


def validate(value: Any, name: str, root: Path = SCHEMAS) -> None:
    """Validate against ``schemas/<name>``. Error details give a location, not content."""
    problems = sorted(
        (
            _code(error),
            "/".join(str(part) for part in error.absolute_schema_path),
        )
        for error in _validator(name, root).iter_errors(value)
    )
    if problems:
        # Sorting puts malformed_timestamp and schema_violation ahead of unknown_field.
        code, where = problems[0]
        raise ContractError(code, where)


def payload_schema(kind: str, version: Any, root: Path = SCHEMAS) -> str:
    """Resolve a kind and payload version to a schema name, or fail closed."""
    match = _KIND.match(kind)
    if not match:
        raise ContractError("unknown_kind")
    if not isinstance(version, str) or not _VERSION.match(version):
        raise ContractError("schema_violation", "payload/schema_version")
    module, name = match.groups()
    prefix = f"{module}/{name}-"
    versions = {key[len(prefix) : -5] for key in schemas(root) if key.startswith(prefix)}
    versions = {item for item in versions if _VERSION.match(item)}
    # Shared building blocks are schemas, but not record payloads.
    if not versions or prefix in ("common/envelope-", "common/record-", "common/defs-"):
        raise ContractError("unknown_kind")
    if version in versions:
        return f"{prefix}{version}.json"
    if version.split(".")[0] not in {item.split(".")[0] for item in versions}:
        raise ContractError("unsupported_major", "payload")
    raise ContractError("unsupported_version", "payload")
