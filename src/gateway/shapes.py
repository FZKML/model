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
    kinds = {
        "string": lambda top: {"type": "string", "maxLength": top},
        "integer": lambda top: {"type": "integer", "minimum": 0, "maximum": top},
        "boolean": lambda _: {"type": "boolean"},
    }
    return {
        "type": "object", "additionalProperties": False,
        "required": [field["name"] for field in fields if field["required"]],
        "properties": {field["name"]: kinds[field["type"]](field["maximum"]) for field in fields},
    }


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
        item, top = value[name], field["maximum"]
        good = {
            "string": lambda: type(item) is str and len(item) <= top,
            "integer": lambda: type(item) is int and 0 <= item <= top,
            "boolean": lambda: type(item) is bool,
        }[field["type"]]()
        if not good:
            raise ContractError(code)
    return value
