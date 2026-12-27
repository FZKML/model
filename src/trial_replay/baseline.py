"""The reference arm: ordinary code that reads the same prompt. It abstains wherever a rule cannot settle the task."""

from fractions import Fraction
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, loads, sha256

ABSTAIN: dict[str, Any] = {"abstain": True}


def code_digest() -> str:
    """Pins this arm. Another version of this file is another baseline."""
    return sha256(Path(__file__).read_bytes())


def solve(prompt: str) -> str:
    """Weighted means and lost tests can be computed. Everything else is left to someone else."""
    lines = [line.removeprefix("DATA ") for line in prompt.splitlines() if line.startswith("DATA ")]
    try:
        data = loads(lines[0].encode()) if len(lines) == 1 else None
    except ContractError:
        data = None
    answer = ABSTAIN
    if isinstance(data, dict) and set(data) == {"clients"}:
        answer = _mean(data["clients"])
    elif isinstance(data, dict) and set(data) == {"before", "after"}:
        before, after = data["before"], data["after"]
        answer = {"worse": sorted(name for name in after if before.get(name) == "pass" and after[name] != "pass")}
    return canonical(answer).decode()


def _mean(clients: list[dict[str, int]]) -> dict[str, Any]:
    total = sum(item["samples"] for item in clients)
    mean = Fraction(sum(item["samples"] * item["mean"] for item in clients), total)
    return {"numerator": mean.numerator, "denominator": mean.denominator}
