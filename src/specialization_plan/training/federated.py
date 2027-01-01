"""Bind S11's synthetic represented-update evidence to one scripted step."""

from copy import deepcopy

from fzkml_common import ContractError, Record, parse_time, reference, seal

from .manifest import RUN, digest, synthetic

ROUND = "specialization.training_federated_round"


def _check(run: Record, body: dict, step: int) -> None:
    plan, policy = run["payload"], run["payload"]["federated"]
    if policy is None or (
        body["run"], body["base"], body["seed"], body["step"], body["target"], body["oracle_target"], body["oracle"], body["split"]
    ) != (digest(run), plan["base"], plan["seed"], step, policy["target"], policy["oracle_target"], policy["oracle"], plan["split"]):
        raise ContractError("training_round_mismatch")
    if body["dense"] != body["stacked"]:
        raise ContractError("training_round_parity")
    sites = {site["site"]: site for site in policy["sites"]}
    updates = body["updates"]
    unique = {item["site"] for item in updates}
    if not policy["minimum_sites"] <= len(unique) == len(updates) or not unique <= sites.keys():
        raise ContractError("training_round_sites")
    for item in updates:
        site = sites[item["site"]]
        if (item["train"], item["holdout"]) != (site["train"], site["holdout"]):
            raise ContractError("training_round_membership")
        if item["rank"] > site["rank_cap"]:
            raise ContractError("training_round_rank")


def federated_round(run: Record, *, step: int, base: str, seed: int, target: str, oracle_target: str, oracle: str, split: str,
                    updates: list[dict], dense: str, stacked: str, at: str) -> Record:
    """Import exact synthetic result digests. Computation stays with the S11 oracle."""
    synthetic(run, RUN)
    if not isinstance(updates, list) or any(not isinstance(row, dict) for row in updates):
        raise ContractError("training_round_sites")
    env = run["envelope"]
    body = {"schema_version": "1.0.0", "synthetic": True, "run": digest(run), "step": step,
            "base": base, "seed": seed, "target": target, "oracle_target": oracle_target, "oracle": oracle, "split": split,
            "updates": deepcopy(updates), "encoding": "alpha_over_rank_then_weighted_dense",
            "dense": dense, "stacked": stacked, "independent_acceptance": "NOT_OBTAINED"}
    body["updates"].sort(key=lambda update: str(update.get("site")) if isinstance(update, dict) else "")
    record = seal(kind=ROUND, subject_id=env["subject"]["id"], payload=body, purpose="synthetic_test",
                  created_at=at, policy_epoch=env["policy_epoch"], actor={"id": "producer:scripted_training", "role": "producer"},
                  outcome="NO_DECISION", reasons=["synthetic_only"], inputs=[reference("run", run)])
    check_round(run, record, step, at)
    return record


def check_round(run: Record, record: Record, step: int, at: str) -> None:
    synthetic(record, ROUND)
    env, config = record["envelope"], run["envelope"]
    if (env["policy_epoch"] != config["policy_epoch"] or env["inputs"] != [reference("run", run)]
            or not parse_time(config["created_at"]) <= parse_time(env["created_at"]) <= parse_time(at)
            or not 1 <= step <= run["payload"]["budget"]["steps"]
            or [item["site"] for item in record["payload"]["updates"]] != sorted(item["site"] for item in record["payload"]["updates"])):
        raise ContractError("training_round_mismatch")
    _check(run, record["payload"], step)
