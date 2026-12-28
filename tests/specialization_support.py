"""Invented items for a specialization study. The texts are made up and only their sketches are used."""

import hashlib
from typing import Any

from specialization_plan import sketch
from specialization_plan.study import GATES, METRICS

NOW, UNTIL, CUTOFF = "2026-06-01T00:00:00Z", "2026-12-01T00:00:00Z", "2026-03-01T00:00:00Z"
EARLY, LATE = "2026-01-01T00:00:00Z", "2026-04-01T00:00:00Z"


def digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def text(name: str, count: int = 40) -> str:
    return " ".join(hashlib.sha256(f"{name}:{number}".encode()).hexdigest()[:8] for number in range(count))


def item(name: str, body: str | None = None, **changes: Any) -> dict[str, Any]:
    body = text(name) if body is None else body
    return {
        "id": f"item:{name}", "domain": "privacy_accounting", "kind": "data", "source": f"source:{name}", "revision": "1",
        "content_sha256": digest(body), "sketch": sketch(body), "observed_at": EARLY, "derived_from": [], "disclosure": "complete",
        "rights": {"operation": "fine_tuning", "artifact_digest": digest(body), "expires_at": "2027-06-01T00:00:00Z"},
        "reviewer": "person:reviewer", "exposed": False, "withdrawn": False, **changes,
    }


def arm(name: str, **changes: Any) -> dict[str, Any]:
    trained = name in ("lora", "qlora")
    return {
        "arm": name, "base": digest("base"), "tokenizer": digest("tokenizer"), "runtime": digest("runtime"),
        "adapter_base": digest("base") if trained else None, "adapter_tokenizer": digest("tokenizer") if trained else None,
        "training_code": digest("code") if trained else None, "target_modules": ["q_proj", "v_proj"] if trained else [],
        "rank": 16 if trained else None, "hyperparameters": [{"name": "learning_rate", "value": "0.0001"}] if trained else None, **changes,
    }


def study(split: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0", "domains": ["privacy_accounting"], "split": split["items_sha256"],
        "arms": [arm(name) for name in ("baseline", "retrieval", "tools", "lora", "qlora")], "seeds": [1, 2, 3],
        "metrics": [{"name": name, "direction": "min", "margin": "0.05"} for name in sorted(METRICS)], "gates": sorted(GATES),
        "budget": {"device_hours": 0, "memory_bytes": 0, "storage_bytes": 0, "cost_micros": 0}, "adapter_format": "safetensors",
        "frozen_baseline": digest("base"), "retention_days": 90, "authorization": "NOT_OBTAINED", **changes,
    }
