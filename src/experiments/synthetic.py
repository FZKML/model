"""Small paired experiments that really run, on invented numbers, with a known outcome.

python -m experiments.synthetic [--check]

One slope is fitted by gradient descent at four invented sites. Everything is integer or exact
arithmetic, so each machine must get the same cards. The scenarios were chosen so that every kind of
finding occurs, losses and failures included. They test the analysis. They say nothing about
federated learning, about Core's number formats or about proofs.
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, payload_digest, sha256

from .card import STAGES, analyse

Payload = dict[str, Any]
Records = dict[str, list[tuple[int, int]]]
HERE = Path(__file__).resolve().parent
EXPECTED = HERE / "expected.json"
SITES, GROUPS = ("site-a", "site-b", "site-c", "site-d"), ("group-1", "group-2")
SEEDS, ROUNDS, STEPS, TEST = tuple(range(1, 13)), 6, 2, 25
ONE, NOTE = 1 << 16, 16  # A slope in 2**-16, an outcome in 1/16.
AT = datetime(2030, 1, 2, tzinfo=UTC)
SCALE = 1000


@dataclass(frozen=True)
class Scenario:
    """What happens in one invented world, and the two arms compared in it."""

    text: str
    factor: str
    baseline: str
    treatment: str
    endpoint: str = "error"
    kind: str = "better"
    margin: int = 0
    records: int = 3  # Training records per site and group.
    noise: int = 24  # The largest error of an outcome, in 1/16.
    slopes: tuple[int, int, int, int] = (16, 16, 16, 16)  # True slope per site, in 1/16.
    grid: int = ONE  # An update is sent as a multiple of 1/grid.
    dropout: tuple[int, int] = (0, 1)
    abort: bool = False  # Whether one missing site ends the run.
    faulty: tuple[int, int] = (0, 1)  # How often a site sends a wrong slope.


SCENARIOS = {
    "federation-scarce": Scenario(
        "Averaging helps sites with the same rule and few noisy records.", "aggregation", "local", "mean",
        dropout=(1, 8)),
    "federation-noiseless": Scenario(
        "Averaging helps sites whose records already determine the rule.", "aggregation", "local", "mean", noise=0),
    "federation-plentiful": Scenario(
        "Averaging gains over 50 thousandths for sites with the same rule and many good records.", "aggregation",
        "local", "mean", margin=50, noise=4, records=40),
    "federation-shifted": Scenario(
        "Averaging helps sites with different rules.", "aggregation", "local", "mean", slopes=(8, 16, 24, 32)),
    "federation-one-site-differs": Scenario(
        "Averaging helps when one site of four follows another rule.", "aggregation", "local", "mean",
        noise=64, records=2, slopes=(16, 16, 16, 24)),
    "federation-some-runs-abort": Scenario(
        "Averaging helps when a missing site ends the run and sites are seldom missing.", "aggregation", "local",
        "mean", dropout=(1, 60), abort=True),
    "federation-most-runs-abort": Scenario(
        "Averaging helps when a missing site ends the run and sites are often missing.", "aggregation", "local",
        "mean", dropout=(1, 20), abort=True),
    "precision-fine": Scenario(
        "Sending slopes as multiples of 1/256 loses at most 10 thousandths.", "update_grid", "65536", "256",
        kind="not_worse", margin=10),
    "precision-coarse": Scenario(
        "Sending slopes as multiples of 1/2 loses at most 10 thousandths.", "update_grid", "65536", "2",
        kind="not_worse", margin=10, slopes=(12, 12, 12, 12)),
    "verification-with-faults": Scenario(
        "Refusing updates that a recomputation contradicts helps when some are wrong.", "verification", "none",
        "recompute", faulty=(1, 10)),
    "verification-work": Scenario(
        "Recomputing every update adds at most 25 per cent work.", "verification", "none", "recompute",
        endpoint="work", kind="not_worse", margin=250),
}


def _nearest(value: Fraction) -> int:
    return round(value)  # Ties to even.


def _cells(scenario: Scenario) -> list[Payload]:
    return [
        {"id": f"{split}-{site}-{group}", "site": site, "subgroup": group, "split": split, "records": count,
         # The invented people. Their numbers are drawn anew for every seed.
         "members": sha256(canonical([split, site, group, count]))}
        for split, count in (("train", scenario.records), ("test", TEST)) for site in SITES for group in GROUPS
    ]


def _draw(scenario: Scenario, seed: int) -> Records:
    """Both arms of one seed get the same records."""
    found: Records = {}
    for cell in _cells(scenario):
        # One source for each cell, so that changing one leaves the others alone.
        source = random.Random(int(sha256(f"{seed}/{cell['id']}".encode())[7:], 16))
        slope = scenario.slopes[SITES.index(cell["site"])]
        rows = []
        for _ in range(cell["records"]):
            x = source.randrange(1, 9) * source.choice((-1, 1))
            wrong = source.randrange(-scenario.noise, scenario.noise + 1) if cell["split"] == "train" else 0
            rows.append((x, slope * x + wrong))
        found[cell["id"]] = rows
    return found


def _train(slope: int, rows: list[tuple[int, int]]) -> int:
    for _ in range(STEPS):
        pull = sum((slope * x - y * (ONE // NOTE)) * x for x, y in rows)
        slope -= _nearest(Fraction(pull, 64 * len(rows)))
    return slope


def execute(scenario: Scenario, arm: str, seed: int, attempt: int = 1) -> Payload:
    """What one run did: status, client counts, bytes sent, work and the slope each site ends with."""
    data = _draw(scenario, seed)
    training = {site: [row for group in GROUPS for row in data[f"train-{site}-{group}"]] for site in SITES}
    setting = {"aggregation": "mean", "update_grid": str(scenario.grid), "verification": "none", scenario.factor: arm}
    grid, checked, local = int(setting["update_grid"]), setting["verification"] == "recompute", setting["aggregation"] == "local"
    # Arms of one seed meet the same absences and faults.
    chance = random.Random(int(sha256(f"{seed}/{attempt}/events".encode())[7:], 16))
    slopes, shared = dict.fromkeys(SITES, 0), 0
    clients, sent, recomputed = dict.fromkeys(STAGES, 0), 0, 0
    failure = None
    for _ in range(ROUNDS):
        answers = []
        for site in SITES:
            absent = chance.randrange(scenario.dropout[1]) < scenario.dropout[0]
            faulty = chance.randrange(scenario.faulty[1]) < scenario.faulty[0]
            clients["eligible"] += 1
            clients["invited"] += 1
            if local:
                slopes[site] = _train(slopes[site], training[site])
            elif absent:
                failure = "client_missing" if scenario.abort else None
                if failure:
                    break
                continue
            clients["completed"] += 1
            if local:
                for stage in ("verified", "accepted", "released"):
                    clients[stage] += 1
                continue
            honest = _nearest(Fraction(_train(shared, training[site]) * grid, ONE))
            given = honest + 8 * grid if faulty else honest
            sent += 8
            # Recomputing needs the site's records. That is an oracle of this toy, not a protocol.
            recomputed += checked
            if checked and given != honest:
                continue
            for stage in ("verified", "accepted", "released"):
                clients[stage] += 1
            answers.append(given)
        if failure:
            break
        if answers:
            shared = _nearest(Fraction(sum(answers) * ONE, grid * len(answers)))
    if not local:
        slopes = dict.fromkeys(SITES, shared)
    return {
        "failure": failure, "clients": clients, "bytes": sent, "slopes": slopes, "data": data,
        "work": (clients["completed"], recomputed),
    }


def _results(scenario: Scenario, done: Payload) -> list[Payload]:
    trained, recomputed = done["work"]
    planned = ROUNDS * len(SITES)
    rows = []
    for cell in _cells(scenario):
        if cell["split"] == "test":
            loss = sum(
                (done["slopes"][cell["site"]] * x - y * (ONE // NOTE)) ** 2 for x, y in done["data"][cell["id"]]
            )
            rows.append((cell["site"], cell["subgroup"], loss))
    scopes = [("all", None), *(("site", site) for site in SITES), *(("subgroup", group) for group in GROUPS)]
    found = []
    for kind, name in scopes:
        chosen = [loss for site, group, loss in rows if name in (None, site, group)]
        records = TEST * len(chosen)
        error = _nearest(Fraction(sum(chosen) * SCALE, records * ONE * ONE))
        # Thousandths of the work of one full training. Every site has equally many records.
        work = _nearest(Fraction((trained + recomputed) * SCALE, planned))
        for endpoint, value in (("error", error), ("work", work)):
            found.append({"endpoint": endpoint, "scope": {"kind": kind, "id": name}, "value": value, "records": records})
    return found


def _time(minutes: int) -> str:
    return (AT + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def registration(name: str) -> Payload:
    scenario = SCENARIOS[name]
    settings = {
        "aggregation": "mean", "generator": sha256(Path(__file__).read_bytes()), "initialization": "zero", "model": "one-slope",
        "objective": "squared-error", "optimizer": "gradient-descent-1/64", "preprocessing": "none",
        "training_population": "train-cells", "tuning_budget": "zero", "update_grid": str(scenario.grid), "verification": "none",
    }
    return {
        "schema_version": "1.0.0", "synthetic": True, "registered_at": "2030-01-01T00:00:00Z",
        "approval": {"approver": "synthetic:approver", "at": "2030-01-01T06:00:00Z", "record": sha256(name.encode())},
        "hypothesis": {"id": name, "text": scenario.text, "kind": scenario.kind, "margin": scenario.margin},
        "arms": [
            {"id": value, "role": role, "settings": [{"name": k, "value": v} for k, v in {**settings, scenario.factor: value}.items()]}
            for role, value in (("baseline", scenario.baseline), ("treatment", scenario.treatment))
        ],
        "factor": [scenario.factor],
        "population": {
            "target": "Invented records of four invented sites.", "sites": list(SITES), "missing_sites": [],
            "split_unit": "person",
            "time": {"train": {"from": "2029-01-01T00:00:00Z", "until": "2029-07-01T00:00:00Z"},
                     "test": {"from": "2029-07-01T00:00:00Z", "until": "2030-01-01T00:00:00Z"}},
            "noniid": {"kind": "none" if len(set(scenario.slopes)) == 1 else "concept_shift",
                       "text": f"True slopes in sixteenths: {', '.join(map(str, scenario.slopes))}."},
        },
        "cells": _cells(scenario),
        "federation": {
            "rounds": ROUNDS, "clients_per_round": len(SITES), "selection": "all_sites",
            "dropout": {"num": scenario.dropout[0], "den": scenario.dropout[1]},
            "dropout_handling": "abort_run" if scenario.abort else "average_the_rest",
            "aggregation": "mean", "weighting": "equal",
        },
        "endpoints": [
            {"id": "error", "metric": "mean_squared_error", "primary": scenario.endpoint == "error", "higher_is_better": False, "scale": SCALE},
            {"id": "work", "metric": "training_passes", "primary": scenario.endpoint == "work", "higher_is_better": False, "scale": SCALE},
        ],
        "subgroups": [{"id": group, "minimum_records": TEST, "largest_loss": max(scenario.margin, 50)} for group in GROUPS],
        "analysis": {
            "seeds": list(SEEDS), "maximum_attempts": 2, "minimum_pairs": 6, "interval": "paired_percentile_bootstrap",
            "resamples": 2000, "resampling_seed": 32, "error": {"num": 1, "den": 20}, "stopping": "fixed", "exclusions": [],
        },
        "privacy": {"claim": "none", "assessment": None}, "reproduction": None,
        "budget": {"seconds": 60, "bytes": 1 << 20}, "supersedes": None,
        "limitations": [
            "The scenario was chosen for its outcome. It tests the analysis and describes no method.",
            "Times and seconds belong to the invented setting. Nobody measured them.",
            "The approver is invented. No person approved this registration.",
        ],
    }


def runs(name: str, item: Payload) -> list[Payload]:
    """Every attempt, failed ones included. A failed run is repeated once, as registered."""
    scenario, found, this = SCENARIOS[name], [], payload_digest(item)
    cells = {split: [cell["id"] for cell in item["cells"] if cell["split"] == split] for split in ("train", "test")}
    for arm in (scenario.baseline, scenario.treatment):
        for seed in SEEDS:
            for attempt in range(1, item["analysis"]["maximum_attempts"] + 1):
                done = execute(scenario, arm, seed, attempt)
                minute = 2 * len(found)
                found.append({
                    "schema_version": "1.0.0", "synthetic": True, "registration": this, "arm": arm, "seed": seed,
                    "attempt": attempt, "started_at": _time(minute), "finished_at": _time(minute + 1),
                    "status": "failed" if done["failure"] else "completed", "failure": done["failure"], "exclusion": None,
                    "trained_cells": cells["train"], "evaluated_cells": [] if done["failure"] else cells["test"],
                    "clients": done["clients"], "cost": {"seconds": 60, "bytes": done["bytes"]},
                    "results": [] if done["failure"] else _results(scenario, done),
                })
                if not done["failure"]:
                    break
    return found


def card(name: str) -> Payload:
    item = registration(name)
    return analyse(item, runs(name, item), at="2030-01-10T00:00:00Z")


def summary(name: str) -> Payload:
    """The parts of a card that must come out the same everywhere."""
    found = card(name)
    main = next(entry for entry in found["estimates"] if entry["primary"] and entry["scope"]["kind"] == "all")
    return {
        "finding": found["finding"], **{key: main[key] for key in ("difference", "low", "high")},
        "pairs": found["pairs"], "clients": found["clients"], "cost": found["cost"], "problems": found["problems"],
        "failures": sum(entry["event"] == "failed" for entry in found["ledger"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare with expected.json and fail on any difference")
    arguments = parser.parse_args()
    found = {name: summary(name) for name in SCENARIOS}
    if arguments.check:
        if found != json.loads(EXPECTED.read_text()):
            raise ContractError("expected_outcome_differs")
        print(f"{len(found)} scenarios as expected")
        return
    print(json.dumps(found, indent=2))


if __name__ == "__main__":
    main()
