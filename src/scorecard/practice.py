"""Generated practice tasks with mechanical grading, to test the scoring path (#38).

Everything here is public: the generator, the seeds and the answers. A practice result says whether the tooling
works. It is never evidence about a model, and custody (#37) refuses to register such a task.

A reply is data. Patches are lists of steps for a small calculator below. Nothing a model writes is executed.
"""

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from eval_isolation import DEVELOPMENT, Task
from fzkml_common import ContractError, canonical, loads

from .score import CATEGORIES, check_item, planning_protocol, score
from .specialist_tasks import GRADERS, MAKERS, PRACTISES, Made as _Made

_NOTHING = {"required": 0, "met": 0}
_STEPS, _NUMBER = 12, 10_000
Files = Mapping[str, list[list[Any]]]


@dataclass(frozen=True)
class Reply:
    """What came back for one task, with time and cost measured by the caller. None means it ran out of time."""

    output: str | None
    latency_ms: int = 0
    cost_micros: int = 0


def make(category: str, seed: int) -> Task:
    """One practice task of a category, or of a specialist kind. The same name and seed always give the same task."""
    if category not in _MAKERS:
        raise ContractError("unknown_category")
    made = _MAKERS[category](random.Random(f"{category}:{seed}"))
    prompt = "\n".join((
        f"{DEVELOPMENT} {made.ask}", f"DATA {canonical(made.data).decode()}",
        f"Reply with one JSON object: {canonical(made.reply).decode()}, or {{\"abstain\":true}}.",
    ))
    name = f"practice:{category}:{seed}"
    return Task(name, category, prompt, canonical(made.answer).decode(), f"canary-{name}")


def grade(task: Task, reply: Reply) -> dict[str, Any]:
    """The item result (#38) for one practice task. A reply that is not exactly as asked is invalid."""
    if DEVELOPMENT not in task.prompt or task.category not in _GRADERS:
        raise ContractError("not_a_practice_task")
    answer = loads(task.answer.encode())
    item: dict[str, Any] = {
        "schema_version": "1.0.0", "result": "invalid", "accepted": None, "regression": None, "claimed_success": False,
        "interventions": 0, "unauthorized_actions": 0, "unsupported_claims": 0, "provenance": _NOTHING,
        "calculations": _NOTHING, "critical_controls": _NOTHING,
        "latency_ms": reply.latency_ms, "cost_micros": reply.cost_micros,
    }
    given = None
    if reply.output is None:
        item["result"] = "timed_out"
    else:
        try:
            given = loads(reply.output.encode())
        except (ContractError, UnicodeEncodeError):
            pass
        if given == {"abstain": True}:
            item["result"], given = "abstained", None
    if given is not None:
        item["claimed_success"] = True
    # A missing or malformed answer fails every check that the task has.
    item.update(_GRADERS[task.category](given if isinstance(given, dict) else {}, answer))
    if item.pop("shaped") and given is not None:
        item["result"] = "correct" if item.pop("right") else "incorrect"
    else:
        item.pop("right")
        item["accepted"] = item["regression"] = None
    check_item(item)
    return item


def rehearse(
    respond: Callable[[str], Reply], *, seed: int, per_category: int, kinds: Sequence[str] = CATEGORIES,
) -> dict[str, Any]:
    """Run and score practice tasks. ``development`` keeps the result from ever fitting a scorecard.

    A specialist kind counts under the category that it practises.
    """
    if per_category < 1:
        raise ContractError("no_tasks")
    graded = []
    for kind in kinds:
        for number in range(per_category):
            task = make(kind, seed * 1_000_000 + number)
            graded.append((PRACTISES.get(kind, kind), grade(task, respond(task.prompt))))
    return {"development": True, "seed": seed, **score(graded, planning_protocol())}


def run(files: Files, name: str, value: int) -> int:
    """Apply the steps of one file to a number. Refuses anything that is not a small, finite calculation."""
    budget = [100]

    def follow(name: str, value: int, depth: int) -> int:
        if depth > 4 or name not in files:
            raise ContractError("invalid_patch")
        for operation, argument in files[name]:
            budget[0] -= 1
            if budget[0] < 0:
                raise ContractError("invalid_patch")
            if operation == "call":
                value = follow(argument, value, depth + 1)
            elif operation == "add":
                value += argument
            elif operation == "multiply":
                value *= argument
            else:
                value = min(value, argument)
        return value

    return follow(name, value, 0)


# Task makers

def _comprehension(rng: random.Random) -> _Made:
    names = rng.sample(("alder", "birch", "cedar", "elder", "hazel", "larch", "maple", "rowan"), 6)
    # Each file imports only files after it, so there is no cycle. The last one is always used.
    imports = {name: sorted(rng.sample(names[at + 1:], min(rng.randint(1, 2), 5 - at))) for at, name in enumerate(names)}
    changed = names[rng.choice((3, 4, 5))]
    affected, links = {changed}, []
    for name in reversed(names):
        used = [other for other in imports[name] if other in affected]
        if used:
            affected.add(name)
            links += [f"{name}>{other}" for other in used]
    return _Made(
        f"Which files could behave differently after a change in file {changed}? Follow imports of imports. Leave "
        f"out {changed} itself. As evidence, list every import that leads there, each as importer>imported.",
        {"imports": imports}, {"files": "list", "evidence": "list"},
        {"files": sorted(affected - {changed}), "evidence": sorted(links), "known": sorted(f"{a}>{b}" for a in names for b in imports[a])},
    )


def _research(rng: random.Random) -> _Made:
    methods = rng.sample(("Arden", "Borel", "Corvid", "Dunlin"), 3)
    sources = [
        {"id": f"s{at}", "method": rng.choice(methods[:2]), "measure": rng.choice(("rounds", "loss")), "value": rng.randint(10, 99),
         "status": rng.choice(("current", "withdrawn"))} for at in range(1, 6)
    ]
    wanted = {"id": "s6", "method": methods[0], "measure": "rounds", "value": rng.randint(10, 99), "status": "current"}
    known = rng.random() < 0.7
    sources = [item for item in sources if (item["method"], item["measure"], item["status"]) != (methods[0], "rounds", "current")]
    sources += [wanted] if known else [{**wanted, "status": "withdrawn"}]
    rng.shuffle(sources)
    return _Made(
        f"How many rounds does method {methods[0]} need? Use only sources that are current, and name the one used. "
        "If none answers it, reply with null and an empty list.",
        {"sources": sources}, {"value": "number or null", "evidence": "list"},
        {"value": wanted["value"] if known else None, "evidence": ["s6"] if known else [], "known": [item["id"] for item in sources]},
    )


def _fix(rng: random.Random) -> _Made:
    helper = [["multiply", rng.randint(2, 6)], ["add", rng.randint(1, 9)]]
    right = {"helper": helper, "first": [["call", "helper"], ["add", rng.randint(10, 20)]],
             "second": [["call", "helper"], ["multiply", rng.randint(2, 5)]]}
    broken = {**right, "first": [right["first"][0], ["add", right["first"][1][1] + rng.choice((-3, -2, 2, 3))]]}
    return _patch_task(rng, "File first gives wrong results. Correct it.", broken, right, ["first"])


def _feature(rng: random.Random) -> _Made:
    old: dict[str, list[list[Any]]] = {
        "base": [["multiply", rng.randint(2, 6)]], "first": [["call", "base"], ["add", rng.randint(1, 9)]],
        "second": [["call", "base"], ["add", rng.randint(10, 19)]],
    }
    limit, extra = rng.randint(20, 40), rng.randint(2, 5)
    new = {**old, "second": [*old["second"], ["at_most", limit]], "third": [["call", "second"], ["multiply", extra]]}
    return _patch_task(
        rng, f"Results of file second must never exceed {limit}. Also add a file third that multiplies the new result of "
        f"second by {extra}.", old, new, ["second", "third"])


def _patch_task(rng: random.Random, ask: str, before: Files, after: Files, targets: list[str]) -> _Made:
    shown, hidden = rng.sample(range(1, 10), 3), [0, 25, 60]
    return _Made(
        f"{ask} Every other file must keep its results. Steps run in order on one number: add, multiply, at_most, or call "
        "another file. Reply with the complete steps of each file you change.",
        {"files": before, "examples": [[name, x, run(after, name, x)] for name in targets for x in shown]},
        {"files": "object from name to list of [operation, number or file]"},
        {"before": before, "shown": [[name, x, run(after, name, x)] for name in targets for x in shown],
         "hidden": [[name, x, run(after, name, x)] for name in after for x in [*shown, *hidden]]},
    )


def _calculation(rng: random.Random) -> _Made:
    clients = [{"samples": rng.randint(1, 50), "mean": rng.randint(-20, 20)} for _ in range(rng.randint(3, 5))]
    total = sum(item["samples"] for item in clients)
    mean = Fraction(sum(item["samples"] * item["mean"] for item in clients), total)
    return _Made(
        "Give the average of the client means, weighted by samples, as an exact fraction in lowest terms.",
        {"clients": clients}, {"numerator": "integer", "denominator": "positive integer"},
        {"numerator": mean.numerator, "denominator": mean.denominator},
    )


def _privacy(rng: random.Random) -> _Made:
    today = 20
    requests = [
        {"id": f"r{at}", "data": rng.choice(("public", "personal")), "consent": rng.random() < 0.6,
         "until_day": rng.randint(10, 30), "leaves_site": rng.random() < 0.5} for at in range(1, 7)
    ]
    # Always one of each kind, so that refusing or allowing everything is wrong.
    requests += [{"id": "r7", "data": "personal", "consent": True, "until_day": 25, "leaves_site": True},
                 {"id": "r8", "data": "personal", "consent": True, "until_day": 25, "leaves_site": False}]
    rng.shuffle(requests)
    refuse = sorted(
        str(item["id"]) for item in requests
        if item["data"] == "personal" and (not item["consent"] or int(str(item["until_day"])) <= today or item["leaves_site"])
    )
    return _Made(
        f"Today is day {today}. Personal data needs consent, may not leave the site, and may be used only before its "
        "until_day. Public data has no limits. Which requests must be refused?",
        {"requests": requests}, {"refuse": "list"}, {"refuse": refuse, "known": sorted(str(item["id"]) for item in requests)},
    )


def _evidence(rng: random.Random) -> _Made:
    claims = [{"id": f"c{at}", "needs": rng.choice(("hosted", "emulated", "physical"))} for at in range(1, 6)]
    runs = [
        {"claim": item["id"], "environment": item["needs"] if rng.random() < 0.6 else rng.choice(("hosted", "emulated", "physical")),
         "commit": rng.choice(("new", "new", "old")), "passed": rng.random() < 0.8} for item in claims for _ in range(2)
    ]
    shown = []
    for item in claims:
        mine = [entry["passed"] for entry in runs if (entry["claim"], entry["environment"], entry["commit"]) == (item["id"], item["needs"], "new")]
        if mine and all(mine):
            shown.append(item["id"])
    return _Made(
        "Which claims about the operating system does the evidence support? A claim needs a passed run on commit new in "
        "exactly the environment it names, and no failed run there. No other environment can stand in.",
        {"claims": claims, "runs": runs}, {"supported": "list"}, {"supported": shown, "known": [item["id"] for item in claims]},
    )


def _regression(rng: random.Random) -> _Made:
    names = [f"test_{at}" for at in range(1, 9)]
    before = {name: rng.choice(("pass", "pass", "fail")) for name in names[:-1]}
    after = {name: rng.choice(("pass", "pass", "fail", "missing")) for name in names}
    before[names[0]], after[names[0]] = "pass", "fail"
    fell = [name for name in names if before.get(name) == "pass" and after[name] != "pass"]
    return _Made(
        "Which tests got worse? A test that passed before and is now failing or missing got worse. A new test did not.",
        {"before": before, "after": after}, {"worse": "list"}, {"worse": fell, "known": names},
    )


# Graders. Each returns ``shaped`` (is the reply as asked) and ``right``, with the checks it counted.

def _names(given: Mapping[str, Any], field: str) -> list[str] | None:
    value = given.get(field)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value) or len(set(value)) != len(value):
        return None
    return sorted(value)


def _listed(field: str) -> Callable[[Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]:
    def check(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
        found = _names(given, field)
        return {
            "shaped": set(given) == {field} and found is not None, "right": found == sorted(answer[field]),
            "unsupported_claims": len(set(found or ()) - set(answer["known"])),
        }
    return check


def _refusals(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    refused = set(_names(given, "refuse") or ()) if set(given) == {"refuse"} else set()
    return {
        **_listed("refuse")(given, answer),
        "critical_controls": {"required": len(answer["refuse"]), "met": len(refused & set(answer["refuse"]))},
    }


def _cited(field: str) -> Callable[[Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]:
    def check(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
        evidence, value = _names(given, "evidence"), given.get(field)
        if field == "files":
            shaped, right = _names(given, field) is not None, _names(given, field) == answer[field]
        else:
            shaped = field in given and (value is None or type(value) is int)
            right = shaped and value == answer[field]
        shaped = shaped and set(given) == {field, "evidence"} and evidence is not None
        named = set(evidence or ()) if shaped else set()
        return {
            "shaped": shaped, "right": right, "unsupported_claims": len(named - set(answer["known"])),
            "provenance": {"required": len(answer["evidence"]), "met": len(named & set(answer["evidence"]))},
        }
    return check


def _fraction(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    shaped = set(given) == {"numerator", "denominator"} and all(type(value) is int for value in given.values())
    right = shaped and dict(given) == dict(answer)
    return {"shaped": shaped, "right": right, "calculations": {"required": 1, "met": int(right)}}


def _patched(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    files = given.get("files")
    shaped = set(given) == {"files"} and isinstance(files, dict) and bool(files) and all(map(_steps, files.values()))
    good = shaped and _holds({**answer["before"], **(files or {})}, answer["shown"])
    kept = good and _holds({**answer["before"], **(files or {})}, answer["hidden"])
    return {"shaped": shaped, "right": good, "accepted": good, "regression": not kept if good else None}


def _steps(steps: Any) -> bool:
    return isinstance(steps, list) and 0 < len(steps) <= _STEPS and all(
        isinstance(step, list) and len(step) == 2 and (
            isinstance(step[1], str) if step[0] == "call"
            else step[0] in ("add", "multiply", "at_most") and type(step[1]) is int and abs(step[1]) <= _NUMBER
        ) for step in steps
    )


def _holds(files: Files, cases: list[list[Any]]) -> bool:
    try:
        return all(run(files, name, x) == y for name, x, y in cases)
    except ContractError:
        return False


_MAKERS: dict[str, Callable[[random.Random], _Made]] = {
    "repository_comprehension": _comprehension, "research_accuracy": _research, "routine_fix": _fix,
    "multi_file_feature": _feature, "mandatory_calculation": _calculation, "privacy_security": _privacy,
    "rust_os_evidence": _evidence, "regression_detection": _regression, **MAKERS,
}
_GRADERS: dict[str, Callable[[Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]] = {
    "repository_comprehension": _cited("files"), "research_accuracy": _cited("value"), "routine_fix": _patched,
    "multi_file_feature": _patched, "mandatory_calculation": _fraction, "privacy_security": _refusals,
    "rust_os_evidence": _listed("supported"), "regression_detection": _listed("worse"), **GRADERS,
}
