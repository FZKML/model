"""Replay fixtures from written replies. They describe no real model."""

from capacity_support import cell, host, layout
from scorecard import specialist
from support import copy, encode, reseal
from trial_replay import Load, Review, service
from trial_support import Trials, mixed
from trust_support import T1


def build() -> dict[str, bytes]:
    trials, tasks = Trials(), mixed(2)
    alpha = trials.worlds["alpha"]
    plan = trials.plan(tasks)
    steps = {tasks[0].id: [alpha.step(answer=TimeoutError(), elapsed_ms=None), alpha.step()], tasks[1].id: [alpha.step()]}
    done = trials.replay(tasks, {"alpha": steps}, {"alpha": {tasks[1].id: Review(60, None)}}, plan)
    builds = {arm["id"]: arm["build"] for arm in plan["payload"]["arms"]}
    layouts = {"alpha": layout(build=builds["alpha"]), "beta": layout(build=builds["beta"], cache=None)}
    served = service(plan, done, layouts, host(accelerator_bytes=cell(8_000_000)), Load(2, 512, 4, 500), now=T1)
    cases = trials.plan([specialist.make("rust_features", 1, 0), specialist.make("rust_features", 1, 1, "suggested_answer")])
    trials.close()
    unknown = next(item for item in done.attempts if item["payload"]["cost_micros"] is None)

    promoted, real, priced, ranked = (copy(done.report) for _ in range(4))
    promoted["payload"]["eligible_for_promotion"] = True
    real["payload"]["synthetic"] = False
    priced["payload"]["arms"][0]["cost_per_accepted"]["value"] = 5
    ranked["payload"]["pairs"][0]["finding"] = "CANDIDATE_BETTER"
    measured, sorted_ = copy(served), copy(served)
    measured["payload"]["measured"] = {"tokens_per_second": 40}
    sorted_["payload"]["ranking"] = ["alpha", "beta"]
    answered = copy(unknown)
    answered["payload"]["task"] = tasks[0].id
    blind = copy(plan)
    blind["payload"]["tasks"][0] = "synthetic:blind:1"
    older = copy(cases)
    older["payload"]["schema_version"] = "1.0.0"
    files = {
        "invalid/schema_violation--specialist-case-in-an-older-plan.json": reseal(older),
        "valid/plan.json": plan,
        "valid/plan-with-specialist-cases.json": cases,
        "valid/report.json": done.report,
        "valid/service.json": served,
        "valid/attempt-with-unknown-cost.json": unknown,
        "invalid/schema_violation--report-allows-promotion.json": reseal(promoted),
        "invalid/schema_violation--report-says-real.json": reseal(real),
        "invalid/schema_violation--cost-per-accepted-without-a-decision.json": reseal(priced),
        "invalid/schema_violation--written-replies-rank-an-arm.json": reseal(ranked),
        "invalid/schema_violation--service-says-measured.json": reseal(measured),
        "invalid/schema_violation--service-ranks-arms.json": reseal(sorted_),
        "invalid/unknown_field--attempt-names-its-task.json": reseal(answered),
        "invalid/schema_violation--plan-with-a-blind-task.json": reseal(blind),
    }
    return {name: encode(record) for name, record in files.items()}
