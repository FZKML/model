"""Run the public specialist practice suite with answer-free aggregate output."""

import argparse
import json
import resource
import time

from fzkml_common import ContractError, canonical, loads

from .practice import Reply
from .specialist import ALL_SLICES, abstaining_arm, compare, credulous_arm, full_suite, reference_arm, stale_arm

# Whole authoring templates go together. Changing the seed alone would keep near-duplicate prompts
# in both splits. Both revisions and every variant of each template go to the same split.
TUNING = ("rust_features", "experiment_provenance", "privacy_evidence", "checker_scope", "commitment_openings", "citation_abstention")
EVALUATION = tuple(name for name in ALL_SLICES if name not in TUNING)


def incomplete_arm(prompt: str) -> Reply:
    """Keep the deterministic answer but omit a required citation when there are several."""
    reply = reference_arm(prompt)
    asked = loads(reply.output.encode()) if reply.output else {}
    if len(asked.get("citations", ())) > 1:
        asked["citations"].pop()
    return Reply(canonical(asked).decode())


def run(seed: int, per_slice: int) -> dict:
    if set(TUNING) & set(EVALUATION) or set(TUNING + EVALUATION) != set(ALL_SLICES):
        raise ContractError("overlapping_families")
    start = time.perf_counter()
    tasks = full_suite(seed, per_slice)
    arms = {"baseline": reference_arm, "partial_citations": incomplete_arm, "stale": stale_arm,
            "credulous": credulous_arm, "abstaining": abstaining_arm}
    result = {}
    for tag, scope in (("tuning", TUNING), ("test", EVALUATION)):
        rows = [task for task in tasks if task.category in scope]
        result[tag] = compare(rows, arms, slices=scope, diagnostics=True)
        baseline = next(arm for arm in result[tag]["arms"] if arm["arm"] == "baseline")
        result[tag]["pairs"] = sum(row["paired"]["input_families"] for row in baseline["slices"])
    return {"seed": seed, "development": True, "independent_acceptance": "NOT_OBTAINED", "splits": result,
            "wall_ms": round(1000 * (time.perf_counter() - start)),
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=163)
    parser.add_argument("--cases-per-slice", type=int, default=50)
    options = parser.parse_args()
    print(json.dumps(run(options.seed, options.cases_per_slice), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
