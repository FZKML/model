"""A paired experiment that never happened. Every number is invented by ``value``."""

from support import copy, digest

from fzkml_common import payload_digest

SITES = ("site-a", "site-b", "site-c")
GROUPS = ("group-1", "group-2")
SEEDS = list(range(8))
SETTINGS = {
    "aggregation": "local", "initialization": "init-1", "model": "linear-2", "objective": "squared-loss",
    "optimizer": "sgd-rate-1", "preprocessing": "none", "training_population": "train-cells", "tuning_budget": "zero",
}


def _split(name: str, digit: int) -> list[dict]:
    return [
        {"id": f"{name}-{s}-{g}", "site": site, "subgroup": group, "split": name, "records": 10,
         "members": "sha256:" + f"{digit}{s}{g}".rjust(64, "0")}
        for s, site in enumerate(SITES) for g, group in enumerate(GROUPS)
    ]


CELLS = [*_split("train", 1), *_split("test", 2)]
TRAIN = [cell["id"] for cell in CELLS if cell["split"] == "train"]
TEST = [cell["id"] for cell in CELLS if cell["split"] == "test"]


def registration(**changes: object) -> dict:
    def arm(name: str, role: str, **settings: str) -> dict:
        return {"id": name, "role": role,
                "settings": [{"name": k, "value": v} for k, v in {**SETTINGS, **settings}.items()]}

    return copy({
        "schema_version": "1.0.0", "synthetic": True, "registered_at": "2030-01-01T00:00:00Z",
        "approval": {"approver": "synthetic:approver", "at": "2030-01-01T06:00:00Z", "record": digest("1")},
        "hypothesis": {"id": "federation-helps", "text": "Federated averaging lowers held-out error against local training.",
                       "kind": "better", "margin": 0},
        "arms": [arm("local", "baseline"), arm("federated", "treatment", aggregation="mean")],
        "factor": ["aggregation"],
        "population": {
            "target": "Synthetic records of three invented sites.", "sites": [*SITES, "site-d"],
            "missing_sites": [{"site": "site-d", "reason": "no_records"}], "split_unit": "person",
            "time": {"train": {"from": "2029-01-01T00:00:00Z", "until": "2029-07-01T00:00:00Z"},
                     "test": {"from": "2029-07-01T00:00:00Z", "until": "2030-01-01T00:00:00Z"}},
            "noniid": {"kind": "label_skew", "text": "Label shares differ between the sites."},
        },
        "cells": CELLS,
        "federation": {"rounds": 1, "clients_per_round": 3, "selection": "all_sites", "dropout": {"num": 0, "den": 1},
                       "dropout_handling": "abort_round", "aggregation": "mean", "weighting": "equal"},
        "endpoints": [
            {"id": "error", "metric": "mean_squared_error", "primary": True, "higher_is_better": False, "scale": 1000},
            {"id": "accuracy", "metric": "accuracy", "primary": False, "higher_is_better": True, "scale": 1000},
        ],
        "subgroups": [{"id": group, "minimum_records": 20, "largest_loss": 5} for group in GROUPS],
        "analysis": {"seeds": SEEDS, "maximum_attempts": 2, "minimum_pairs": 5, "interval": "paired_percentile_bootstrap",
                     "resamples": 1000, "resampling_seed": 1, "error": {"num": 1, "den": 20}, "stopping": "fixed",
                     "exclusions": ["generator_fault"]},
        "privacy": {"claim": "none", "assessment": None}, "reproduction": None,
        "budget": {"seconds": 300, "bytes": 100000}, "supersedes": None,
        "limitations": ["All values are invented. They describe no method."], **changes,
    })


def run(item: dict, arm: str, seed: int, gain: int = 20, *, group_2: int | None = None, **changes: object) -> dict:
    """``gain`` is what the federated arm wins on both endpoints; ``group_2`` overrides it there."""
    def value(endpoint: str, scope: str) -> int:
        won = 0 if arm == "local" else gain if scope != "group-2" or group_2 is None else group_2
        # The arms share the seed's own level. A small wobble keeps the pairs from being identical.
        level = 100 + 7 * seed + (seed % 3 if arm == "federated" else 0)
        return level - won if endpoint == "error" else 500 + level + won

    scopes = [("all", None, 60), *(("site", s, 20) for s in SITES), *(("subgroup", g, 30) for g in GROUPS)]
    return copy({
        "schema_version": "1.0.0", "synthetic": True, "registration": payload_digest(item), "arm": arm, "seed": seed,
        "attempt": 1, "started_at": "2030-01-01T12:00:00Z", "finished_at": "2030-01-01T12:01:00Z",
        "status": "completed", "failure": None, "exclusion": None, "trained_cells": TRAIN, "evaluated_cells": TEST,
        "clients": dict.fromkeys(("eligible", "invited", "completed", "verified", "accepted", "released"), 3),
        "cost": {"seconds": 60, "bytes": 0 if arm == "local" else 5000},
        "results": [
            {"endpoint": e, "scope": {"kind": kind, "id": name}, "value": value(e, name or ""), "records": records}
            for e in ("error", "accuracy") for kind, name, records in scopes
        ], **changes,
    })


def runs(item: dict, gain: int = 20, **options: object) -> list[dict]:
    return [run(item, arm, seed, gain, **options) for arm in ("local", "federated") for seed in SEEDS]  # type: ignore[arg-type]


def failed(item: dict, arm: str, seed: int, **changes: object) -> dict:
    return run(item, arm, seed, **{"status": "failed", "failure": "out_of_memory", "results": [], **changes})  # type: ignore[arg-type]
