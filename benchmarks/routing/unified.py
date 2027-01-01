"""Matched synthetic plan replay for the single-checkpoint orchestration boundary."""

import argparse
import json
from collections import Counter
from resource import RUSAGE_SELF, getrusage
from time import perf_counter

from offline import install
from fzkml_common import canonical, sha256
from scorecard import percentile
from unified_support import Lab, cases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plans", type=int, default=24)
    arguments = parser.parse_args()
    selected = list(cases())[:arguments.plans]
    if not 1 <= arguments.plans <= len(selected):
        parser.error("--plans must pick between 1 and 24 cases")
    install()
    lab = Lab()
    try:
        plans = [(lab.plan(name, stages), stages) for name, stages in selected]
        results = {}
        for arm in ("deterministic", "one_checkpoint", "future_specialization"):
            wall_us, states, stage_states = [], Counter(), Counter()
            generations = 0
            before = len(lab.desk.provider.calls)
            for plan, stages in plans:
                start = perf_counter()
                events = {} if arm == "future_specialization" else lab.tool_results(stages)
                if arm == "one_checkpoint":
                    for stage in stages:
                        if stage.tool is None:
                            events[stage.id] = lab.generate(plan, stage, events)
                checked = lab.trace(plan, arm, events)["payload"]
                wall_us.append(round((perf_counter() - start) * 1_000_000))
                states[checked["state"]] += 1
                stage_states.update(row["state"] for row in checked["stages"])
                generations += sum(row["receipt"] is not None for row in checked["stages"])
            calls = len(lab.desk.provider.calls) - before
            if calls != generations:
                raise RuntimeError("synthetic generation count mismatch")
            results[arm] = {"plans": dict(states), "stages": dict(stage_states), "provider_calls": calls,
                            "p50_wall_us": percentile(wall_us, 50), "p95_wall_us": percentile(wall_us, 95)}
        print(json.dumps({"synthetic": True, "independent_acceptance": "NOT_OBTAINED", "plans": len(plans),
                          "matched_plan_set": sha256(canonical([plan["envelope"]["digest"] for plan, _ in plans])),
                          "budget_per_plan": plans[0][0]["payload"]["budget"], "arms": results,
                          "peak_rss_kib": getrusage(RUSAGE_SELF).ru_maxrss}, indent=2, sort_keys=True))
    finally:
        lab.close()


if __name__ == "__main__":
    main()
