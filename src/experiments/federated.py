"""Matched federation learning comparisons on deterministic synthetic data."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from random import Random
from typing import Any

from fzkml_common import ContractError, canonical, payload_digest, sha256

from .card import STAGES, analyse
from .overlap import Alias, CellSnapshot, Member, Membership, alias_digest, member_digest

Payload = dict[str, Any]
Vector = tuple[int, int]
Row = tuple[int, int, int]
MODES = ("centralized", "local_only", "fedavg", "fedprox")
CONTRASTS = (("centralized", "local_only"), ("centralized", "fedavg"), ("local_only", "fedavg"), ("fedavg", "fedprox"))
SITES = ("site-a", "site-b", "site-c", "site-d")
GROUPS = ("group-a", "group-b")
SEEDS, ROUNDS, STEPS = tuple(range(8)), 6, 2
TRAIN, TEST = 16, 12  # Rows per site and subgroup.
GRID, SCALE, RATE_DENOMINATOR, PROX_DENOMINATOR = 256, 1000, 64, 8
TRAIN_FROM, HOLDOUT_FROM, HOLDOUT_UNTIL = "2029-01-01T00:00:00Z", "2029-07-01T00:00:00Z", "2030-01-01T00:00:00Z"
AT, EXPIRY = "2030-02-01T00:00:00Z", "2030-03-01T00:00:00Z"
EXPECTED = Path(__file__).with_name("federated-expected.json")


@dataclass(frozen=True)
class Scenario:
    tilt: tuple[int, ...]
    dropout_numerator: int = 0
    wait_limit: int = 8


SCENARIOS = {
    "balanced": Scenario((0, 0, 0, 0)),
    "heterogeneous": Scenario((-2, 0, 1, 3)),
    "partial_participation": Scenario((-2, 0, 1, 3), dropout_numerator=2, wait_limit=5),
    "no_participation": Scenario((-2, 0, 1, 3), dropout_numerator=8),
}


def _sample(*parts: Any) -> Random:
    return Random(int(sha256(canonical(list(parts)))[7:], 16))


def configuration(name: str) -> Payload:
    return {
        "scenario": name, "distribution": {**asdict(SCENARIOS[name]), "tilt": list(SCENARIOS[name].tilt)},
        "seed_ids": list(SEEDS), "rounds": ROUNDS, "steps": STEPS, "grid": GRID,
        "rate_denominator": RATE_DENOMINATOR, "prox_denominator": PROX_DENOMINATOR,
        "training_rows_per_cell": TRAIN, "holdout_rows_per_cell": TEST,
        "modes": list(MODES), "contrasts": [list(pair) for pair in CONTRASTS],
    }


def identities(name: str) -> dict[str, str]:
    """Digests of the synthetic generator, initialization, configuration and exact split inputs."""
    training, test = [], []
    for seed in SEEDS:
        data = _dataset(name, seed)
        for destination, split in ((training, "train"), (test, "test")):
            destination.append([seed, [[site, group, [list(row) for row in data[(split, site, group)]]]
                                       for site in SITES for group in GROUPS]])
    return {
        "code": sha256(Path(__file__).read_bytes()), "configuration": payload_digest(configuration(name)),
        "model": payload_digest({"family": "two_weight_linear", "grid": GRID, "initial_weights": [0, 0]}),
        "train": sha256(canonical(training)), "holdout": sha256(canonical(test)),
    }


def _dataset(name: str, seed: int) -> dict[tuple[str, str, str], list[Row]]:
    scenario = SCENARIOS[name]
    found = {}
    for split, count in (("train", TRAIN), ("test", TEST)):
        for site_index, site in enumerate(SITES):
            tilt = scenario.tilt[site_index]
            for group_index, group in enumerate(GROUPS):
                rng = _sample("features", seed, split, site, group)
                rows = []
                for _ in range(count):
                    # Covariate and label shifts vary by site while dropout draws stay independent.
                    x, y = rng.randrange(-3, 4), rng.randrange(-3, 4)
                    x += (tilt > 0) - (tilt < 0)
                    noise = rng.randrange(-2, 3) if split == "train" else 0
                    label = 1 if 2*x + (tilt + 1 - 2*group_index)*y + noise >= 0 else -1
                    rows.append((x, y, label))
                found[split, site, group] = rows
    return found


def _fit(weights: Vector, rows: list[Row], *, proximal: bool = False) -> Vector:
    anchor = weights
    w0, w1 = weights
    for _ in range(STEPS):
        g0 = g1 = 0
        for x, y, label in rows:
            error = w0*x + w1*y - label*GRID
            g0, g1 = g0 + error*x, g1 + error*y
        gradients = Fraction(g0, len(rows)), Fraction(g1, len(rows))
        if proximal:
            gradients = (gradients[0] + Fraction(w0 - anchor[0], PROX_DENOMINATOR),
                         gradients[1] + Fraction(w1 - anchor[1], PROX_DENOMINATOR))
        w0 -= round(gradients[0] / RATE_DENOMINATOR)
        w1 -= round(gradients[1] / RATE_DENOMINATOR)
    return w0, w1


def _weighted_mean(updates: list[Vector], weights: list[int]) -> Vector:
    if not weights or len(updates) != len(weights) or any(weight <= 0 for weight in weights):
        raise ContractError("invalid_update_weights")
    totals = [sum(update[index] * weight for update, weight in zip(updates, weights, strict=True))
              for index in range(2)]
    total_weight = sum(weights)
    return round(Fraction(totals[0], total_weight)), round(Fraction(totals[1], total_weight))


def _active(name: str, seed: int, step: int) -> tuple[list[str], int, int]:
    scenario = SCENARIOS[name]
    rng = _sample("attendance", seed, step)
    active, dropped, late = [], 0, 0
    for site in SITES:
        drop, delay = rng.randrange(8), rng.randrange(1, 9)
        if drop < scenario.dropout_numerator:
            dropped += 1
        elif delay > scenario.wait_limit:
            late += 1
        else:
            active.append(site)
    return active, dropped, late


def _evaluate(data: dict[tuple[str, str, str], list[Row]], weights: dict[str, Vector]) -> list[tuple[str, str, int, int]]:
    cells = []
    for site in SITES:
        w0, w1 = weights[site]
        for group in GROUPS:
            correct = squared = 0
            for x, y, label in data["test", site, group]:
                projected = w0*x + w1*y
                correct += (1 if projected >= 0 else -1) == label
                squared += (projected - label*GRID) ** 2
            cells.append((site, group, correct, squared))
    return cells


def execute(name: str, seed: int, mode: str) -> Payload:
    """Run one fixed-budget synthetic replay and retain every round's measured-by-construction counters."""
    if name not in SCENARIOS or seed not in SEEDS or mode not in MODES:
        raise ContractError("unknown_synthetic_workload")
    data = _dataset(name, seed)
    training = {site: [row for group in GROUPS for row in data["train", site, group]] for site in SITES}
    local = dict.fromkeys(SITES, (0, 0))
    shared: Vector = (0, 0)
    uploaded: set[str] = set()
    trained_sites: set[str] = set()
    bytes_sent = examples = 0
    history, participation, update_batches = [], [], []
    for step in range(ROUNDS):
        batch_digest = None
        active, dropped, late = _active(name, seed, step)
        participation.append((len(active), dropped, late))
        trained_sites.update(active)
        rows = [row for site in active for row in training[site]]
        examples += len(rows) * STEPS
        if mode == "local_only":
            for site in active:
                local[site] = _fit(local[site], training[site])
        elif mode == "centralized" and rows:
            shared = _fit(shared, rows)
            # Three 64-bit scalars per row. A site uploads the same dataset once.
            bytes_sent += sum(len(training[site]) * 24 for site in set(active) - uploaded)
            uploaded.update(active)
        elif active:
            updates = [_fit(shared, training[site], proximal=mode == "fedprox") for site in active]
            weights = [len(training[site]) for site in active]
            batch_digest = payload_digest({
                "scenario": name, "seed": seed, "round": step, "mode": mode, "parent": list(shared),
                "updates": [[site, weight, list(update)] for site, weight, update in zip(active, weights, updates, strict=True)],
            })
            shared = _weighted_mean(updates, weights)
            # Two 64-bit weights sent each way. Dropout and stragglers miss the simulated exchange.
            bytes_sent += len(active) * 32
        update_batches.append(batch_digest)
        weights = local if mode == "local_only" else dict.fromkeys(SITES, shared)
        history.append(_evaluate(data, weights))
    return {"history": history, "participation": participation, "bytes": bytes_sent, "examples": examples,
            "trained_sites": sorted(trained_sites), "update_batches": update_batches,
            "completed": sum(count for count, _, _ in participation),
            "finished": any(count for count, _, _ in participation)}


def _population(name: str) -> tuple[list[Payload], Membership, Payload]:
    cells, snapshots, aliases = [], [], []
    revision = payload_digest({"synthetic_population": name, "train": TRAIN, "test": TEST})
    preprocessing = sha256(b"untransformed synthetic features and labels")
    for split, count, window in (("train", TRAIN, (TRAIN_FROM, HOLDOUT_FROM)), ("test", TEST, (HOLDOUT_FROM, HOLDOUT_UNTIL))):
        for site in SITES:
            for group in GROUPS:
                cell = f"{split}-{site}-{group}"
                members = []
                for j in range(count):
                    token = sha256(f"synthetic/{name}/{cell}/{j}".encode())
                    aliases.append(Alias(site, token, token))
                    members.append(Member(token, token, token, window[0]))
                cells.append({"id": cell, "split": split, "site": site, "subgroup": group,
                              "records": count, "members": member_digest(members)})
                snapshots.append(CellSnapshot(cell, site, split, revision, preprocessing, window, tuple(members)))
    ledger = Membership(tuple(snapshots), tuple(aliases), "2030-01-01T00:00:00Z", EXPIRY)
    return cells, ledger, {"revision": revision, "alias_map": alias_digest(aliases), "preprocessing": preprocessing}


def registration(name: str, pair: tuple[str, str], pins: dict[str, str]) -> tuple[Payload, Membership]:
    cells, ledger, membership = _population(name)
    settings = {"initialization": "zero", "model": pins["model"], "objective": "squared_error_on_synthetic_labels",
                "optimizer": "gradient_descent", "preprocessing": membership["preprocessing"], "training_population": pins["train"],
                "holdout_population": pins["holdout"], "tuning_budget": "zero", "learning_rate": f"1/{RATE_DENOMINATOR}",
                "local_steps": str(STEPS), "proximal_penalty_if_selected": f"1/{PROX_DENOMINATOR}",
                "configuration": pins["configuration"], "code": pins["code"]}
    arms = [{"id": arm, "role": role, "settings": [{"name": key, "value": value} for key, value in
                                                  sorted({**settings, "algorithm": arm}.items())]}
            for role, arm in zip(("baseline", "treatment"), pair, strict=True)]
    scenario = SCENARIOS[name]
    item = {
        "schema_version": "1.1.0", "synthetic": True, "registered_at": "2030-01-01T00:00:00Z",
        "approval": {"approver": "synthetic:approver", "at": "2030-01-01T06:00:00Z", "record": pins["configuration"]},
        "hypothesis": {"id": f"{name}-{pair[1]}-accuracy", "text": "The synthetic treatment improves held-out accuracy.",
                       "kind": "better", "margin": 0},
        "arms": arms, "factor": ["algorithm"], "cells": cells, "membership": membership,
        "population": {"target": "Invented binary classification at four synthetic sites.", "sites": list(SITES),
                       "missing_sites": [], "split_unit": "person", "time": {"train": {"from": TRAIN_FROM, "until": HOLDOUT_FROM},
                       "test": {"from": HOLDOUT_FROM, "until": HOLDOUT_UNTIL}},
                       "noniid": {"kind": "concept_shift" if any(scenario.tilt) else "none",
                                  "text": "Site offsets and subgroup slopes come from the pinned scenario."}},
        "federation": {"rounds": ROUNDS, "clients_per_round": len(SITES), "selection": "shared_seeded_schedule",
                       "dropout": {"num": scenario.dropout_numerator, "den": 8}, "dropout_handling": "reuse_current_without_updates",
                       "aggregation": "registered_arm_algorithm", "weighting": "training_row_count"},
        "endpoints": [
            {"id": "accuracy", "metric": "sign_classification_accuracy", "primary": True, "higher_is_better": True, "scale": SCALE},
            {"id": "loss", "metric": "mean_squared_error", "primary": False, "higher_is_better": False, "scale": SCALE},
        ],
        "subgroups": [{"id": group, "minimum_records": TEST, "largest_loss": 50} for group in GROUPS],
        "analysis": {"seeds": list(SEEDS), "maximum_attempts": 1, "minimum_pairs": 6, "interval": "paired_percentile_bootstrap",
                     "resamples": 1000, "resampling_seed": 241, "error": {"num": 1, "den": 20}, "stopping": "fixed", "exclusions": []},
        "privacy": {"claim": "none", "assessment": None}, "reproduction": None,
        "budget": {"seconds": ROUNDS, "bytes": 1 << 20}, "supersedes": None,
        "limitations": ["No production data, privacy guarantee, or deployment evidence.",
                        "Time is a modeled round counter. Bytes cover scalar payloads only.",
                        "Training uses a two-weight synthetic objective. The fictional approval grants no permission."],
    }
    return item, ledger


def _results(history: list[tuple[str, str, int, int]]) -> list[Payload]:
    results = []
    for kind, name in [("all", None), *(("site", site) for site in SITES), *(("subgroup", group) for group in GROUPS)]:
        rows = [row for row in history if name is None or name == row[0 if kind == "site" else 1]]
        count = len(rows) * TEST
        for endpoint, point in (("accuracy", round(Fraction(sum(row[2] for row in rows) * SCALE, count))),
                                ("loss", round(Fraction(sum(row[3] for row in rows) * SCALE, count * GRID**2)))):
            results.append({"endpoint": endpoint, "scope": {"kind": kind, "id": name}, "records": count, "value": point})
    return results


def _run(item: Payload, mode: str, seed: int, done: Payload) -> Payload:
    start = datetime(2030, 1, 2, tzinfo=UTC) + timedelta(minutes=seed)
    ended = start + timedelta(seconds=ROUNDS)
    clients = {key: (ROUNDS * len(SITES) if key in ("eligible", "invited") else done["completed"]) for key in STAGES}
    train = [cell["id"] for cell in item["cells"] if cell["split"] == "train" and cell["site"] in done["trained_sites"]]
    test = [cell["id"] for cell in item["cells"] if cell["split"] == "test"]
    return {"schema_version": "1.0.0", "synthetic": True, "registration": payload_digest(item), "arm": mode, "seed": seed,
            "attempt": 1, "started_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "finished_at": ended.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "completed" if done["finished"] else "failed", "failure": None if done["finished"] else "no_clients_completed",
            "exclusion": None, "trained_cells": train if done["finished"] else [], "evaluated_cells": test if done["finished"] else [],
            "clients": clients, "cost": {"seconds": ROUNDS, "bytes": done["bytes"]},
            "results": _results(done["history"][-1]) if done["finished"] else []}


def report(name: str) -> Payload:
    """A deterministic report. Every paired card and every failed attempt stays visible."""
    if name not in SCENARIOS:
        raise ContractError("unknown_synthetic_workload")
    pins = identities(name)
    outcomes = {(mode, seed): execute(name, seed, mode) for mode in MODES for seed in SEEDS}
    comparisons = []
    for pair in CONTRASTS:
        item, ledger = registration(name, pair, pins)
        runs = [_run(item, mode, seed, outcomes[mode, seed]) for mode in pair for seed in SEEDS]
        comparisons.append({"arms": list(pair), "registration": item,
                            "card": analyse(item, runs, at=AT, membership=ledger)})
    traces = []
    for (mode, seed), done in outcomes.items():
        traces.append({"mode": mode, "seed": seed, "finished": done["finished"], "examples": done["examples"], "bytes": done["bytes"],
                       "participation": [list(item) for item in done["participation"]], "trained_sites": done["trained_sites"],
                       "update_batches": done["update_batches"],
                       "accuracy_curve": [round(Fraction(sum(row[2] for row in cells)*SCALE, len(cells)*TEST)) for cells in done["history"]]})
    return {"schema_version": "1.0.0", "synthetic": True, "independent_acceptance": "NOT_OBTAINED", "scenario": name,
            "identities": pins, "workload": configuration(name), "comparisons": comparisons, "traces": traces}


def regression_report() -> Payload:
    """Pin the visible measurements without duplicating complete run cards."""
    found = {}
    for name in SCENARIOS:
        value = report(name)
        found[name] = {"report": payload_digest(value), "findings": {"/".join(row["arms"]): row["card"]["finding"]
                                                                       for row in value["comparisons"]}}
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    arguments = parser.add_mutually_exclusive_group(required=True)
    arguments.add_argument("--scenario", choices=tuple(SCENARIOS), help="print a full synthetic report")
    arguments.add_argument("--check", action="store_true", help="compare all four scenarios to their recorded digests")
    options = parser.parse_args()
    if options.check:
        found = regression_report()
        if found != json.loads(EXPECTED.read_text()):
            raise ContractError("expected_outcome_differs")
        print(f"{len(found)} matched scenarios as expected")
    else:
        print(canonical(report(options.scenario)).decode())


if __name__ == "__main__":
    main()
