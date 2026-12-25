"""Helpers shared by test modules. Everything here is synthetic."""

import json
import unittest
from collections.abc import Callable
from typing import Any

from fzkml_common import ContractError, Record, seal
from fzkml_common.canonical import envelope_digest, payload_digest

NOW = "2030-01-02T03:04:05Z"
ACTOR = {"id": "test:producer", "role": "producer"}


def digest(character: str) -> str:
    return "sha256:" + character * 64


def note(text: str = "hello", **changes: Any) -> Record:
    options: dict[str, Any] = {
        "kind": "common.note",
        "subject_id": "synthetic:note:1",
        "payload": {"schema_version": "1.0.0", "synthetic": True, "text": text},
        "purpose": "synthetic_test",
        "actor": ACTOR,
        "policy_epoch": 0,
        "created_at": NOW,
    }
    return seal(**{**options, **changes})


def copy(value: Any) -> Any:
    return json.loads(json.dumps(value))


def reseal(record: Record) -> Record:
    """Recompute digests after tampering, so only the semantic defect remains."""
    record["envelope"]["subject"]["digest"] = payload_digest(record["payload"])
    record["envelope"]["digest"] = envelope_digest(record["envelope"])
    return record


def encode(value: Any) -> bytes:
    """Fixture bytes: readable, sorted, ASCII, one trailing newline."""
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("ascii")


class ContractTest(unittest.TestCase):
    def refused(self, code: str, action: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        with self.assertRaises(ContractError) as caught:
            action(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
