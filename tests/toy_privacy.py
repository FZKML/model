"""A synthetic privacy case that contradicts nothing. Tests break it one way at a time."""

from support import copy, digest

OBSERVERS = [
    ("client-1", "client", []), ("client-2", "client", []), ("coordinator", "coordinator", []),
    ("recipient-1", "recipient", []), ("recipient-2", "recipient", []),
    ("operator", "operator", []), ("network", "network", []), ("ci-logs", "logging", []),
    ("reviewer", "reviewer", []), ("public", "public", []),
    ("two-recipients", "coalition", ["recipient-1", "recipient-2"]),
    ("coordinator-and-network", "coalition", ["coordinator", "network"]),
]
ITEMS = [
    ("witness", "private", None), ("share", "private", None),
    ("clean-sum", "clean", {"item": "share", "threshold": 2}),
    ("model", "release", None), ("log", "operational", None),
]
CLAIMED = ["client-1", "client-2", "coordinator", "network", "public"]


def _one(value: int = 1, per: int = 1) -> dict[str, int]:
    return {"num": value, "den": per}


def case() -> dict:
    """Sensitivity 4, noise a/b = 7/8, so one application costs 4 ln(8/7), just over 0.534."""
    views = {(o, i): {"observer": o, "item": i, "treatment": "not_visible", "shares": []} for o, _, _ in OBSERVERS for i, _, _ in ITEMS}
    for observer in ("client-1", "client-2"):
        views[observer, "witness"]["treatment"] = "post_processing"  # Its own input only.
    for number in ("1", "2"):
        views[f"recipient-{number}", "share"].update(treatment="computationally_hidden", shares=[f"s{number}"])
    views["two-recipients", "share"].update(treatment="explicitly_unprotected", shares=["s1", "s2"])
    views["two-recipients", "clean-sum"]["treatment"] = "explicitly_unprotected"
    views["operator", "clean-sum"]["treatment"] = "explicitly_unprotected"  # It adds the noise.
    for observer, _, _ in OBSERVERS:
        views[observer, "model"]["treatment"] = "accounted_release"
    everyone = [o for o, _, members in OBSERVERS if not members]
    sampling = {"scheme": "none", "rate": None, "secret": False}
    cost = _one(107, 200)
    reservation = {"state": "released", "epsilon": cost, "delta": _one(0)}
    return copy({
        "schema_version": "1.0.0",
        "source": {"repository": "example.invalid/synthetic/toy", "commit": None},
        "observers": [{"id": o, "role": r, "members": m} for o, r, m in OBSERVERS],
        "items": [{"id": i, "class": c, "reconstructed_from": r} for i, c, r in ITEMS],
        "views": list(views.values()),
        "claim": {
            "kind": "differential_privacy", "observers": CLAIMED, "audience": everyone,
            "basis": ["secure_aggregation", "dp_mechanism"], "epsilon": _one(2), "delta": _one(0),
            "mechanism": {
                "unit": "client", "max_contributions": 1, "adjacency": "replace_one",
                "participation": {"cohort": "fixed", "clients": 2}, "sampling": sampling,
                "clipping": {"bound": 2, "enforced_by": "proved_range"},
                "sensitivity": {"value": 4, "adjacency": "replace_one", "derivation": digest("d")},
                "noise": {"family": "discrete_laplace", "a": 7, "b": 8, "calibrated_to": 4,
                          "truncated": False, "arithmetic": "exact", "added_by": "operator"},
                "entropy": {"source": "os_csprng", "honest_shares": 1, "redraw": False},
                "abort": {"depends_on_private_data": False, "visible_to": everyone},
            },
            "accountant": {
                "composition": "basic", "adjacency": "replace_one", "sampling": sampling,
                "epsilon_per_application": cost, "delta_per_application": _one(0),
                "epsilon_budget": _one(2), "delta_budget": _one(0), "timing": "reservation",
            },
        },
        # The second round was aborted once and tried again. Both attempts are paid for.
        "rounds": [{"id": "r1", "attempts": 1}, {"id": "r2", "attempts": 2}],
        "reservations": [
            {"id": "p1", "round": "r1", "attempt": 1, "sequence": 1, "entropy": "e1", **reservation},
            {"id": "p2", "round": "r2", "attempt": 1, "sequence": 3, "entropy": "e2", **reservation, "state": "aborted"},
            {"id": "p3", "round": "r2", "attempt": 2, "sequence": 4, "entropy": "e3", **reservation},
        ],
        "releases": [
            {"id": "m1", "item": "model", "reservation": "p1", "sequence": 2, "payload": digest("1"), "audience": everyone},
            {"id": "m1-again", "item": "model", "reservation": "p1", "sequence": 3, "payload": digest("1"), "audience": ["public"]},
            {"id": "m2", "item": "model", "reservation": "p3", "sequence": 5, "payload": digest("2"), "audience": everyone},
        ],
        "observations": [
            {"observer": "public", "item": "model", "payload": digest("1")},
            {"observer": "coordinator", "item": "model", "payload": digest("2")},
        ],
        "limitations": ["Synthetic. No participant, witness or run is described."],
    })


def view(value: dict, observer: str, item: str) -> dict:
    return next(v for v in value["views"] if (v["observer"], v["item"]) == (observer, item))
