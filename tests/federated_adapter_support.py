"""Bounded rational references for synthetic federated adapter updates (#262)."""

from dataclasses import dataclass
from fractions import Fraction
from random import Random
from typing import TypeAlias

from experiments.registration import check
from fzkml_common import ContractError, payload_digest, seal
from toy_experiments import registration

Matrix: TypeAlias = tuple[tuple[int | Fraction, ...], ...]
BASE = payload_digest({"synthetic_model": "one_linear_layer", "rows": 3, "columns": 4})
TARGET = "linear.weight"
SITES = ("site-a", "site-b", "site-c")
SEEDS = range(48)


@dataclass(frozen=True)
class Round:
    index: int
    rank_caps: tuple[int, ...]
    active: tuple[str, ...]
    rows: int = 3
    columns: int = 4
    base: str = BASE
    target: str = TARGET


@dataclass(frozen=True)
class Update:
    site: str
    round: int
    rank: int
    weight: int
    alpha: int
    left: Matrix
    right: Matrix
    base: str = BASE
    target: str = TARGET


def _matrix(value: Matrix, rows: int, columns: int) -> bool:
    return isinstance(value, tuple) and len(value) == rows and all(
        isinstance(row, tuple) and len(row) == columns and all(type(cell) is int and abs(cell) <= 8 for cell in row)
        for row in value
    )


def _multiply(a: Matrix, b: Matrix) -> Matrix:
    columns = tuple(zip(*b, strict=True))
    return tuple(tuple(sum(x * y for x, y in zip(row, column, strict=True)) for column in columns) for row in a)


def _weighted_sum(matrices: tuple[Matrix, ...], weights: tuple[Fraction, ...]) -> Matrix:
    return tuple(tuple(sum(weight * value for weight, value in zip(weights, column, strict=True))
                       for column in zip(*rows, strict=True)) for rows in zip(*matrices, strict=True))


def _coefficients(updates: tuple[Update, ...]) -> tuple[Fraction, ...]:
    total = sum(update.weight for update in updates)
    return tuple(Fraction(update.weight * update.alpha, total * update.rank) for update in updates)


def _validate(plan: Round, updates: tuple[Update, ...]) -> None:
    if (type(plan.index) is not int or plan.index < 0
            or any(type(size) is not int or not 1 <= size <= 4 for size in (plan.rows, plan.columns))
            or len(plan.rank_caps) != len(SITES) or any(type(rank) is not int or not 1 <= rank <= 4 for rank in plan.rank_caps)
            or plan.base != BASE or plan.target != TARGET):
        raise ContractError("invalid_adapter_round")
    if not updates:
        raise ContractError("adapter_no_updates")
    sites = tuple(update.site for update in updates)
    if (len(sites) > len(SITES) or len(set(sites)) != len(sites) or set(sites) != set(plan.active)
            or len(sites) != len(plan.active) or any(site not in SITES for site in sites)):
        raise ContractError("adapter_site_mismatch")
    for update in updates:
        if update.base != plan.base:
            raise ContractError("adapter_base_mismatch")
        if update.target != plan.target:
            raise ContractError("adapter_target_mismatch")
        if type(update.round) is not int or update.round != plan.index:
            raise ContractError("adapter_round_mismatch")
        cap = plan.rank_caps[SITES.index(update.site)]
        if type(update.rank) is not int or not 1 <= update.rank <= cap:
            raise ContractError("adapter_rank_mismatch")
        if any(type(value) is not int or not 1 <= value <= 16 for value in (update.weight, update.alpha)):
            raise ContractError("invalid_adapter_scale_or_weight")
        if not (_matrix(update.left, plan.rows, update.rank) and _matrix(update.right, update.rank, plan.columns)):
            raise ContractError("adapter_shape_or_component_mismatch")


def evaluate(plan: Round, updates: tuple[Update, ...]) -> dict:
    """Use dense products, stacking, naive means, and an explicitly shared factor."""
    _validate(plan, updates)
    updates = tuple(sorted(updates, key=lambda verified: verified.site))
    factors = _coefficients(updates)
    total = sum(update.weight for update in updates)
    weights = tuple(Fraction(update.weight, total) for update in updates)
    dense = _weighted_sum(tuple(_multiply(update.left, update.right) for update in updates), factors)
    stacked_left = tuple(tuple(factor * cell for update, factor in zip(updates, factors, strict=True)
                               for cell in update.left[row]) for row in range(plan.rows))
    stacked_right = tuple(row for update in updates for row in update.right)
    naive = shared = None
    if len({update.rank for update in updates}) == 1:
        right = _weighted_sum(tuple(update.right for update in updates), weights)
        left = _weighted_sum(tuple(update.left for update in updates), factors)
        naive = _multiply(left, right)
        shared_right = updates[0].right
        if all(update.right == shared_right for update in updates):
            shared = _multiply(left, shared_right)
    return {"dense": dense, "stacked": _multiply(stacked_left, stacked_right), "naive": naive, "shared": shared,
            "sent_scalars_by_site": {update.site: update.rank * (plan.rows + plan.columns) for update in updates},
            "stacked_rank_bound": len(stacked_right)}


def seeded(seed: int) -> tuple[Round, tuple[Update, ...]]:
    rng = Random(seed)
    profile = seed % 4
    caps = (2, 2, 2) if profile < 2 else (1, 2, 3)
    active = SITES if profile < 3 else (SITES[0], SITES[2])
    plan = Round(seed + 1, caps, active)

    def generate(rows: int, columns: int, tilt: int = 0) -> Matrix:
        return tuple(tuple(rng.randint(-3, 3) + tilt for _ in range(columns)) for _ in range(rows))

    common = generate(caps[0], plan.columns) if profile == 0 else None
    updates = []
    for site in active:
        index = SITES.index(site)
        rank = caps[index]
        left = generate(plan.rows, rank, index - 1)
        if seed % 6 == 0 and index == 0:
            left = tuple((0,) * rank for _ in range(plan.rows))
        updates.append(Update(site, plan.index, rank, rng.randint(1, 8), rng.randint(1, 7), left,
                              common if common is not None else generate(rank, plan.columns, index - 1)))
    return plan, tuple(updates)


ARMS = (("centralized", "local-only"), ("centralized", "fedavg"), ("fedavg", "fedprox"),
        ("fedavg", "adapter-naive"), ("fedavg", "adapter-shared"), ("fedavg", "adapter-stacked"))


def study_registrations() -> tuple[dict, ...]:
    """Seal proposed contrasts without approval or permission to train."""
    records = []
    for baseline, treatment in ARMS:
        item = registration(approval=None)
        item["hypothesis"] = {"id": f"{treatment}-utility", "text": "The synthetic treatment retains held-out utility.",
                              "kind": "not_worse", "margin": 10}
        fingerprints = {split: payload_digest([row for row in item["cells"] if row["split"] == split])
                        for split in ("train", "test")}
        pinned = {"model": BASE, "training_population": fingerprints["train"], "holdout_population": fingerprints["test"],
                  "adapter_target": TARGET, "client_rank_caps": "1,2,3", "update_scaling": "alpha_over_rank",
                  "clipping": "proposed_l2_update_norm_8", "step_budget": "two_steps_per_round", "tuning_budget": "zero"}
        for arm, name in zip(item["arms"], (baseline, treatment), strict=True):
            settings = {row["name"]: row["value"] for row in arm["settings"]}
            arm["id"] = name
            arm["settings"] = [{"name": key, "value": value} for key, value in
                               sorted({**settings, **pinned, "aggregation": name}.items())]
        for endpoint, metric, higher in (
            ("retention", "retained_capability_accuracy", True), ("convergence", "rounds_to_fixed_loss_threshold", False),
            ("wire-bytes", "total_payload_bytes", False), ("peak-memory", "peak_resident_bytes", False),
        ):
            item["endpoints"].append({"id": endpoint, "metric": metric, "primary": False, "higher_is_better": higher,
                                      "scale": 1000 if endpoint == "retention" else 1})
        item["limitations"].extend(["Per-site utility uses the same fixed held-out error and subgroup loss threshold.",
                                    "A missed convergence threshold remains unobserved, with the budget and failures retained.",
                                    "Approval, membership evidence and rerun protocol are pending."])
        check(item)
        records.append(seal(kind="experiment.registration", subject_id=f"synthetic:adapter-study:{treatment}",
                            payload=item, purpose="synthetic_test", actor={"id": "producer:adapter-oracle", "role": "producer"},
                            policy_epoch=0, created_at=item["registered_at"], outcome="NO_DECISION",
                            reasons=["study_approval_pending"], invalidated_by=["scope_changed", "inputs_changed"]))
    return tuple(records)


def report() -> dict:
    counts = dict.fromkeys(("stacking_agrees", "shared_agrees", "naive_agrees", "naive_differs", "naive_inapplicable",
                            "heterogeneous_rank", "partial_participation", "zero_update", "unequal_weight"), 0)
    for seed in SEEDS:
        plan, updates = seeded(seed)
        value = evaluate(plan, updates)
        counts["stacking_agrees"] += value["stacked"] == value["dense"]
        counts["shared_agrees"] += value["shared"] == value["dense"]
        naive = value["naive"]
        outcome = "naive_inapplicable" if naive is None else "naive_agrees" if naive == value["dense"] else "naive_differs"
        counts[outcome] += 1
        counts["heterogeneous_rank"] += len({update.rank for update in updates}) > 1
        counts["unequal_weight"] += len({update.weight for update in updates}) > 1
        counts["partial_participation"] += len(updates) < len(SITES)
        counts["zero_update"] += any(not any(cell for row in update.left for cell in row) for update in updates)
    plans = study_registrations()
    return {"synthetic": True, "independent_acceptance": "NOT_OBTAINED", "cases": len(SEEDS), "counts": counts,
            "study_registrations": [record["envelope"]["digest"] for record in plans]}


if __name__ == "__main__":
    from fzkml_common import canonical

    print(canonical(report()).decode())
