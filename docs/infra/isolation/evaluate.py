#!/usr/bin/env python3
"""Judge isolation candidates and size memory. Reads one local file; measures and buys nothing.

  python3 docs/infra/isolation/evaluate.py     print the decision table
"""

import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REQUIRED = (
    "own_guest_kernel", "reset_guaranteed", "host_credentials_absent", "devices_approved",
    "network_blocked_outside_guest", "limits_enforced_outside_guest",
)
ANSWERS, BASES = ("yes", "no", "unknown"), ("measured", "published", "design", "none")


def judge(candidate: dict[str, Any]) -> tuple[str, list[str]]:
    """One "no" disqualifies. Anything not measured here is unknown, whatever a vendor says."""
    facts = candidate["facts"]
    if set(facts) - set(REQUIRED):
        raise ValueError("unknown_fact")
    for fact in facts.values():
        if fact["answer"] not in ANSWERS or fact["basis"] not in BASES:
            raise ValueError("unknown_answer")
        if (fact["answer"] == "unknown") != (fact["basis"] == "none"):
            raise ValueError("answer_without_basis")
    failed = [name for name in REQUIRED if facts.get(name, {}).get("answer") == "no"]
    if failed:
        return "DISQUALIFIED", failed
    open_ = [
        name for name in REQUIRED
        if (facts.get(name, {}).get("answer"), facts.get(name, {}).get("basis")) != ("yes", "measured")
    ]
    return ("UNKNOWN", open_) if open_ else ("ELIGIBLE_FOR_REVIEW", [])


def model_bytes(
    *, parameters: int, bits_per_weight: int, layers: int, kv_heads: int, head_size: int,
    kv_bits: int, context_tokens: int, parallel: int, runtime_bytes: int,
) -> dict[str, int]:
    """Estimated memory for one loaded model. Attention without compression or sliding windows."""
    values = locals().copy()
    if any(type(value) is not int or value < 1 for value in values.values()):
        raise ValueError("size_not_positive")
    weights = -(-parameters * bits_per_weight // 8)
    per_token = -(-2 * layers * kv_heads * head_size * kv_bits // 8)
    cache = per_token * context_tokens * parallel
    return {
        "weights": weights, "kv_per_token": per_token, "kv_cache": cache,
        "total": weights + cache + runtime_bytes,
    }


def fits(total: int, *, installed: int, reserved: int, headroom_percent: int = 20) -> bool:
    """Does it fit beside the system and other services, with headroom left free?"""
    return total * 100 <= (installed - reserved) * (100 - headroom_percent)


def workers(*, jobs_per_hour: int, p95_seconds: int, busy_percent: int = 70) -> int:
    """Workers needed so that they are busy at most ``busy_percent`` of the time."""
    if jobs_per_hour < 0 or p95_seconds < 1 or not 0 < busy_percent <= 100:
        raise ValueError("size_not_positive")
    return -(-jobs_per_hour * p95_seconds * 100 // (3600 * busy_percent))


def main() -> None:
    for candidate in json.loads((HERE / "candidates.json").read_text())["candidates"]:
        result, reasons = judge(candidate)
        print(f"{candidate['name']}: {result} ({', '.join(reasons) or 'nothing open'})")


if __name__ == "__main__":
    main()
