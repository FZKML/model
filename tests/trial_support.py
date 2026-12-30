"""Two written providers behind real gateways, and a command that replays them.

  python3 tests/trial_support.py report --tasks 10    print the report, after adding it up again
  python3 tests/trial_support.py service --tasks 10   print what the trial would ask of an invented host
  python3 tests/trial_support.py bench --tasks 10     time the harness, which is real, on written replies, which are not
"""

import argparse
import json
import random
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    ROOT = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(ROOT / name) for name in ("tools", "src", "tests")]
    import offline

    offline.install()

from dataclasses import replace

import capacity_support
from eval_isolation import Task
from fzkml_common import Record, canonical
from gateway import Message, Result
from gateway.adapters import HttpResponse
from gateway.offline import OfflineProvider
from gateway_support import PUBLIC, GatewayWorld
from model_support import BUILDER, use
from scorecard import CATEGORIES
from scorecard.practice import make
from trial_replay import (
    Arm, Caps, Clock, Load, Replay, Review, Route, Step, check_replay, compile_plan, completion, cost_breakdown, replay, service, solve,
)
from trust_support import T0, T1

SECRET = b"synthetic trial secret".ljust(32, b"-")
ABSTAIN = '{"abstain":true}'
CAPS = Caps(attempts=2, task_ms=10_000, peak_bytes=1000, arm_cost_micros=1_000_000)
BACKENDS = {"alpha": "llama_cpp", "beta": "vllm"}
PRICES = {"alpha": (1000, 2000), "beta": (4000, 8000)}
PARTS = (
    "card.md", "config.json", "licence.txt", "provenance.json", "runtime.img", "sbom.json", "tokenizer.json", "weights-1.safetensors",
)
SEED = 7


class Provider(GatewayWorld):
    """One small qualified build, its signed profile and a lease. No file or model stands behind it."""

    def __init__(self, arm: str, **profile: Any) -> None:
        self.arm, self.time = arm, Clock(T1)
        super().__init__()
        self.identity = replace(
            self.identity, backend=BACKENDS[arm], destination=f"http://{arm}.invalid:8080", served_name=f"synthetic/{arm}", context_tokens=4096,
        )
        given, made = PRICES[arm]
        self.signed = self.profile(**{
            "max_output_tokens": 256, "tools": [],
            "price": {"input_microunits_per_kilotoken": given, "output_microunits_per_kilotoken": made}, **profile,
        })
        self.name = self.lease("writer", operations=["request_inference"], budget={
            "actions": 10_000, "cpu_seconds": 0, "tokens": 1 << 40, "output_bytes": 1 << 40, "cost_microunits": 1 << 40,
        })
        self.sampling = {"temperature_milli": 0, "seed": SEED}
        self.most = 256

    def payload(self) -> dict[str, Any]:
        train, test = self.dataset("train", main=("one", "two")), self.dataset("test", main=("three",))
        parts = [self.component(name, f"synthetic {self.arm} {name}".encode()) for name in PARTS]
        parts[-1]["shard"] = {"index": 1, "count": 1}
        return self.bind({
            "schema_version": "1.0.0", "name": f"synthetic/{self.arm}", "components": parts,
            "compatibility": {"config_vocabulary_size": 64, "tokenizer_vocabulary_size": 60}, "quantization": None, "adapters": [],
            "base_model": None, "datasets": [use(train, "pretraining", "main"), use(test, "evaluation", "main")],
            "training_data_disclosure": "complete", "loads_repository_code": False, "builder": BUILDER,
        })

    def clock(self) -> str:
        return self.time()

    def ask(self, provider: OfflineProvider, prompt: str) -> Result:
        return self.run(
            provider=provider, messages=(Message("user", prompt, PUBLIC),), profile=self.signed, max_output_tokens=self.most,
            sampling=self.sampling, limits={"tokens": 4096, "output_bytes": 1 << 16, "cost_microunits": 1 << 20},
        )

    def route(self) -> Route:
        return Route(self.arm, self.model, self.signed["record"])

    def arm_for(self, script: Mapping[str, Sequence[Step]]) -> Arm:
        return Arm(self.model, self.signed["record"], script, self.ask, self.time)

    def step(self, text: str = ABSTAIN, *, given: int = 100, made: int = 10, answer: HttpResponse | Exception | None = None,
             finish: str = "stop", **used: Any) -> Step:
        used = {"elapsed_ms": 1000, "peak_bytes": 500, "accelerator_bytes": 700, **used}
        reply = completion(self.signed["record"], text, prompt_tokens=given, output_tokens=made, finish=finish)
        return Step(answer or reply, given, **used)


class Trials:
    """Both providers, for as many replays as a test needs."""

    def __init__(self) -> None:
        self.worlds = {name: Provider(name) for name in BACKENDS}

    def close(self) -> None:
        for world in self.worlds.values():
            world.close()

    def plan(self, tasks: Sequence[Task], **options: Any) -> Record:
        routes = options.pop("routes", [world.route() for world in self.worlds.values()])
        return compile_plan(routes, [task.id for task in tasks], **{"seed": SEED, "caps": CAPS, "created_at": T0, "policy_epoch": 0, **options})

    def replay(self, tasks: Sequence[Task], scripts: Mapping[str, Mapping[str, Sequence[Step]]], reviews: Any = None,
               plan: Record | None = None, **options: Any) -> Replay:
        arms = {name: world.arm_for(scripts.get(name, {})) for name, world in self.worlds.items()}
        return replay(plan or self.plan(tasks, **options), arms, reviews=reviews or {}, secret=SECRET, now=T1)


def mixed(count: int) -> list[Task]:
    """Practice tasks of all eight categories in turn."""
    return [make(CATEGORIES[at % len(CATEGORIES)], 1_000 + at) for at in range(count)]


def invented(trials: Trials, tasks: Sequence[Task], seed: int = SEED) -> tuple[dict[str, dict[str, list[Step]]], dict[str, dict[str, Review]]]:
    """Scripts with every kind of trouble in them, always the same for one seed."""
    scripts: dict[str, dict[str, list[Step]]] = {name: {} for name in trials.worlds}
    reviews: dict[str, dict[str, Review]] = {name: {} for name in ("rules", *trials.worlds)}
    for task in tasks:
        for name, world in trials.worlds.items():
            rng = random.Random(f"{seed}:{name}:{task.id}")
            given, made = len(task.prompt.split()), rng.randint(5, 60)
            took = rng.randint(200, 3000)
            good = world.step(
                rng.choice((solve(task.prompt), ABSTAIN)), given=given, made=made, elapsed_ms=took, generation_ms=took // 2, load_ms=900,
            )
            bad = rng.choice((
                world.step(answer=TimeoutError(), given=given, elapsed_ms=4000), world.step("{", given=given, finish="length"),
                world.step(answer=HttpResponse(200, f"http://{name}.invalid:8080", b"<html>"), given=given, elapsed_ms=None),
            ))
            scripts[name][task.id] = [bad, good] if rng.random() < 0.2 else [good]
        for name in reviews:
            reviews[name][task.id] = Review(60, 40)
    return scripts, reviews


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("report", "service", "bench"))
    parser.add_argument("--tasks", type=int, default=10)
    parser.add_argument("--detailed-costs", action="store_true", help="record precise terminal dispositions")
    options = parser.parse_args()
    marks = [time.perf_counter()]
    trials, tasks = Trials(), mixed(options.tasks)
    scripts, reviews = invented(trials, tasks)
    # Enough money per task that a longer run is not simply a run that stops earlier.
    plan = trials.plan(tasks, caps=replace(CAPS, arm_cost_micros=10_000 * options.tasks))
    marks.append(time.perf_counter())
    inside = [0.0]

    def timed(world: Provider) -> Any:
        ask = world.ask

        def measured(provider: OfflineProvider, prompt: str) -> Result:
            start = time.perf_counter()
            try:
                return ask(provider, prompt)
            finally:
                inside[0] += time.perf_counter() - start
        return measured

    for world in trials.worlds.values():
        world.ask = timed(world)  # type: ignore[method-assign]
    done = trials.replay(tasks, scripts, reviews, plan)
    marks.append(time.perf_counter())
    details = cost_breakdown(done, now=T1) if options.detailed_costs else {}
    if not details:
        check_replay(done)
    marks.append(time.perf_counter())
    trials.close()
    if options.what == "service":
        layouts = {arm["id"]: capacity_support.layout(build=arm["build"]) for arm in plan["payload"]["arms"]}
        host = capacity_support.host(accelerator_bytes=capacity_support.cell(8_000_000))
        sys.stdout.write(canonical(service(plan, done, layouts, host, Load(4, 512, 8, 1000), now=T1)).decode() + "\n")
        return 0
    if options.what == "report":
        report = {"report": done.report, "costs": details} if details else done.report
        sys.stdout.write(canonical(report).decode() + "\n")
        return 0
    calls = sum(arm["attempts"]["calls"] for arm in done.report["payload"]["arms"])
    setup, whole, check = (later - earlier for earlier, later in zip(marks, marks[1:], strict=False))
    print(json.dumps({
        "tasks": options.tasks, "attempts": done.report["payload"]["attempts"], "gateway_calls": calls,
        "detailed_costs": {name: {"digest": record["envelope"]["digest"], "dispositions": record["payload"].get("dispositions")}
                           for name, record in details.items()},
        "harness_measured": {
            "setup_seconds": round(setup, 2), "replay_seconds": round(whole, 2), "of_which_gateway_and_broker": round(inside[0], 2),
            "of_which_routing_grading_and_accounting": round(whole - inside[0], 2), "check_seconds": round(check, 2),
            "tasks_per_minute": round(60 * options.tasks / whole, 1), "milliseconds_per_gateway_call": round(1000 * inside[0] / calls),
        },
        "invented_by_the_script": {
            arm["id"]: {"task_ms": arm["task_ms"], "cost_micros": arm["cost_micros"]} for arm in done.report["payload"]["arms"]
        },
        "report": done.report["envelope"]["digest"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
