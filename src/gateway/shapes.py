"""Flat, closed argument shapes. The same shape is sent to a model and checked afterwards."""

from typing import Any

from fzkml_common import ContractError, loads

Fields = list[dict[str, Any]]


def check_fields(fields: Fields) -> None:
    names = [field["name"] for field in fields]
    if names != sorted(set(names)):
        raise ContractError("unsorted_set", "fields")
    if any((field["type"] == "boolean") != (field["maximum"] is None) for field in fields):
        raise ContractError("shape_unbounded")


def json_schema(fields: Fields) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for field in fields:
        limits = {
            "string": {"maxLength": field["maximum"]},
            "integer": {"minimum": 0, "maximum": field["maximum"]},
            "boolean": {},
        }
        properties[field["name"]] = {"type": field["type"], **limits[field["type"]]}
    return {
        "type": "object", "additionalProperties": False,
        "required": [field["name"] for field in fields if field["required"]],
        "properties": properties,
    }


def _fits(item: Any, field: dict[str, Any]) -> bool:
    if field["type"] == "string":
        return type(item) is str and len(item) <= field["maximum"]
    if field["type"] == "integer":
        return type(item) is int and 0 <= item <= field["maximum"]
    return type(item) is bool


def read(text: str, fields: Fields, code: str) -> dict[str, Any]:
    """Parse and check model output. Nothing is repaired, converted or ignored."""
    try:
        value = loads(text.encode())
    except (ContractError, UnicodeEncodeError):
        raise ContractError(code) from None
    known = {field["name"]: field for field in fields}
    if not isinstance(value, dict) or value.keys() - known.keys():
        raise ContractError(code)
    for name, field in known.items():
        if name not in value:
            if field["required"]:
                raise ContractError(code)
            continue
        if not _fits(value[name], field):
            raise ContractError(code)
    return value
