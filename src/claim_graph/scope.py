"""Compare what evidence shows with what a claim says."""

from typing import Any

Scope = dict[str, Any]

PROPERTIES = (
    "definition",
    "arithmetic",
    "functional",
    "conformance",
    "mathematical",
    "performance",
    "empirical",
    "privacy",
    "security",
    "adoption",
)
QUANTIFIERS = ("forall", "exists", "cases")

# The properties each method can speak to. Property must also match exactly, so a unit test
# recorded as arithmetic supports arithmetic claims and nothing else.
METHODS: dict[str, frozenset[str]] = {
    # A paper, vendor or person saying so. Recorded, but supports nothing.
    "statement": frozenset(),
    # Defines a term. Does not show that anything satisfies the definition.
    "specification": frozenset({"definition"}),
    "test": frozenset({"arithmetic", "functional", "conformance"}),
    "exhaustive_test": frozenset({"arithmetic", "functional", "conformance"}),
    "formal_proof": frozenset(
        {"arithmetic", "functional", "conformance", "mathematical", "privacy", "security"}
    ),
    "measurement": frozenset({"performance", "empirical", "adoption"}),
    "analysis": frozenset({"mathematical", "privacy", "security"}),
}
_GENERAL = frozenset({"specification", "exhaustive_test", "formal_proof", "analysis"})


def scope(
    subject: str,
    revision: str,
    predicate: str,
    property: str,
    quantifier: str = "cases",
    parameters: dict[str, list[Any] | None] | None = None,
) -> Scope:
    """``None`` for a parameter means every value it can take."""
    return {
        "subject": subject,
        "revision": revision,
        "predicate": predicate,
        "property": property,
        "quantifier": quantifier,
        "parameters": [
            {"name": name, "values": None if values is None else sorted(values, key=repr)}
            for name, values in sorted((parameters or {}).items())
        ],
    }


def gap(method: str | None, shown: Scope, claimed: Scope) -> str | None:
    """Why this evidence does not cover this claim, or None if it does.

    ``method`` is None when one proposition supports another.
    """
    for field in ("subject", "revision", "predicate", "property"):
        if shown[field] != claimed[field]:
            return f"{field}_mismatch"
    if method is not None and claimed["property"] not in METHODS[method]:
        return "method_insufficient"
    need, have = claimed["quantifier"], shown["quantifier"]
    if need == "forall" and (have != "forall" or method not in _GENERAL | {None}):
        return "quantifier_exceeds_evidence"
    if need == "cases" and have == "exists":
        return "quantifier_exceeds_evidence"
    given = {item["name"]: item["values"] for item in shown["parameters"]}
    wanted = {item["name"]: item["values"] for item in claimed["parameters"]}
    if set(given) - set(wanted):
        # The evidence holds only under a condition that the claim leaves out.
        return "condition_dropped"
    if set(wanted) - set(given):
        return "parameter_not_covered"
    for name, values in wanted.items():
        if given[name] is None:
            if method in ("test", "exhaustive_test", "measurement"):
                return "parameter_not_covered"  # Nobody runs every value of an open range.
            continue
        # One witness is enough for "exists", but it must lie inside the claimed range.
        seen = {repr(value) for value in given[name]}
        asked = None if values is None else {repr(value) for value in values}
        if need == "exists":
            if asked is not None and not seen <= asked:
                return "parameter_not_covered"
        elif asked is None or not asked <= seen:
            return "parameter_not_covered"
    return None
