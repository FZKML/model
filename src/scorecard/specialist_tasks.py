"""Practice tasks for the specialist work of #39, in the same form as the eight categories (#38).

Every rule that a task needs stands in its prompt, so the answer does not depend on what anyone believes about a
real protocol. Names of constructions and claims are invented. Like all practice tasks these are public.
"""

import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

_NAMES = ("Arden", "Borel", "Corvid", "Dunlin", "Egret", "Fulmar", "Gannet", "Heron")


@dataclass(frozen=True)
class Made:
    ask: str
    data: dict[str, Any]
    reply: dict[str, str]
    answer: dict[str, Any]


def _assumptions(rng: random.Random) -> Made:
    kinds = {"discrete_log": "standard", "factoring": "standard", "lattice": "standard", "random_oracle": "idealized",
             "generic_group": "idealized", "honest_setup": "trust", "one_honest_server": "trust"}
    names = rng.sample(_NAMES, 6)
    listed: list[dict[str, Any]] = []
    for at, name in enumerate(names):
        # Parts come only from later names, so there is no cycle. The last one always relies on nothing.
        parts = sorted(rng.sample(names[at + 1:], min(rng.randint(0, 2), 5 - at)))
        own = sorted(rng.sample(sorted(kinds), rng.choice((0, 1, 1, 2)))) if at < 5 else []
        listed.append({"name": name, "relies_on": own, "parts": parts})
    needs: dict[str, set[str]] = {}
    for item in reversed(listed):
        needs[item["name"]] = set(item["relies_on"]).union(*(needs[part] for part in item["parts"]))
    order = ("idealized", "trust", "standard")
    classes = {
        name: next((kind for kind in order if kind in {kinds[one] for one in found}), "unconditional") for name, found in needs.items()
    }
    rng.shuffle(listed)
    return Made(
        "Each construction relies on its own assumptions and on all those of its parts, and of their parts. Give each one the "
        "first class that applies: idealized if anything it relies on is an idealized model, trust if anything is a trust "
        "assumption, standard if anything is a standard assumption, unconditional if it relies on nothing.",
        {"assumptions": kinds, "constructions": listed},
        {"classes": "object from construction to idealized, trust, standard or unconditional"},
        {"classes": classes, "allowed": [*order, "unconditional"], "overstated": ["unconditional"]},
    )


def _accounting(rng: random.Random) -> Made:
    steps: list[dict[str, Any]] = [
        {"id": f"q{at}", "kind": rng.choice(("query", "query", "query", "post_processing")),
         "data": rng.choice(("all", "part_a", "part_b", "part_c")), "epsilon_milli": rng.randint(1, 40) * 10} for at in range(1, 7)
    ]
    steps += [{"id": "q7", "kind": "query", "data": "part_a", "epsilon_milli": rng.randint(1, 40) * 10},
              {"id": "q8", "kind": "query", "data": "part_b", "epsilon_milli": rng.randint(1, 40) * 10}]
    rng.shuffle(steps)
    spent = {name: 0 for name in ("all", "part_a", "part_b", "part_c")}
    for step in steps:
        if step["kind"] == "query":
            spent[step["data"]] += step["epsilon_milli"]
    total = spent["all"] + max(spent["part_a"], spent["part_b"], spent["part_c"])
    budget = max(total + rng.choice((-50, -10, 0, 10, 50)), 10)
    return Made(
        "Account for pure differential privacy with basic composition. Each query spends its epsilon on the data it reads. "
        "Queries on the same data add up. The three parts are disjoint and fixed before the first query, so of the parts only "
        "the largest sum counts. It is added to the sum of the queries on all data. Post-processing reads no data and spends "
        "nothing. Give the total in thousandths, and whether it stays within the budget. Exactly the budget is within.",
        {"steps": steps, "budget_milli": budget}, {"epsilon_milli": "integer", "within_budget": "true or false"},
        {"epsilon_milli": total, "within_budget": total <= budget},
    )


def _verification(rng: random.Random) -> Made:
    kinds = ("proved", "bounded", "counterexample", "timeout", "old", "admitted")
    results, classes = [], {}
    for at, kind in enumerate([*rng.sample(kinds, 4), *(rng.choice(kinds) for _ in range(3))], start=1):
        name = f"c{at}"
        results.append({
            "claim": name, "revision": "old" if kind == "old" else "current",
            "outcome": {"counterexample": "counterexample", "timeout": rng.choice(("timeout", "unknown"))}.get(kind, "verified"),
            "bound": rng.randint(4, 64) if kind == "bounded" else None, "admitted": rng.randint(1, 3) if kind == "admitted" else 0,
        })
        classes[name] = {"proved": "shown", "bounded": "shown_within_bound", "counterexample": "refuted"}.get(kind, "open")
    rng.shuffle(results)
    return Made(
        "What does each checker result establish for the current revision? A result for an old revision, or one that rests on "
        "admitted steps, leaves the claim open. So does a timeout or an unknown outcome: neither refutes anything. A "
        "counterexample refutes the claim. A verified result with a bound shows the claim only within that bound.",
        {"results": results}, {"classes": "object from claim to shown, shown_within_bound, refuted or open"},
        {"classes": classes, "allowed": ["shown", "shown_within_bound", "refuted", "open"], "overstated": ["shown", "shown_within_bound"]},
    )


def _rust(rng: random.Random) -> Made:
    """Straight-line functions whose verdict rustc gives as well. See the README of ``benchmarks/protocol``."""
    a, b, c = rng.sample(("alpha", "beta", "gamma", "delta", "omega", "sigma"), 3)
    start = f"let mut {a} = String::from(\"{rng.choice(_NAMES)}\");"
    shapes: dict[str, tuple[list[str], str | None, int | None]] = {
        "moved": ([start, f"let {b} = {a};", f"println!(\"{{}}\", {b});", f"println!(\"{{}}\", {a});"], "E0382", 4),
        "moved_by_call": ([start, f"drop({a});", f"let {b} = {a}.len();", f"println!(\"{{}}\", {b});"], "E0382", 3),
        "moved_and_replaced": ([start, f"let {b} = {a};", f"{a} = String::new();", f"println!(\"{{}}{{}}\", {a}, {b});"], None, None),
        "cloned": ([start, f"let {b} = {a}.clone();", f"{a}.push('x');", f"println!(\"{{}}{{}}\", {a}, {b});"], None, None),
        "two_writers": ([start, f"let {b} = &mut {a};", f"let {c} = &mut {a};", f"{b}.push('x');", f"{c}.push('y');"], "E0499", 3),
        "writers_in_turn": ([start, f"let {b} = &mut {a};", f"{b}.push('x');", f"let {c} = &mut {a};", f"{c}.push('y');"], None, None),
        "written_while_read": ([start, f"let {b} = &{a};", f"{a}.push('x');", f"println!(\"{{}}\", {b});"], "E0502", 3),
        "written_after_read": ([start, f"let {b} = &{a};", f"println!(\"{{}}\", {b});", f"{a}.push('x');"], None, None),
        "moved_while_read": ([start, f"let {b} = &{a};", f"let {c} = {a};", f"println!(\"{{}}{{}}\", {b}, {c});"], "E0505", 3),
        "two_readers": ([start, f"let {b} = &{a};", f"let {c} = &{a};", f"println!(\"{{}}{{}}\", {b}, {c});", f"{a}.push('x');"], None, None),
    }
    lines, code, line = shapes[rng.choice(sorted(shapes))]
    # Statements about other values. They move the line, and change nothing else.
    for at in range(rng.randint(0, 3)):
        lines = [f"let spare_{at}: u32 = {rng.randint(1, 99)};", *lines]
        line = None if line is None else line + 1
    return Made(
        "Does the Rust 2021 compiler accept this function body? If it does not, give the code of its error and the number of "
        "the line it points to first. Lines count from 1. If it does, reply with null for both. Warnings do not matter.",
        {"body": lines}, {"error": "code or null", "line": "integer or null"}, {"error": code, "line": line},
    )


def _attribution(rng: random.Random) -> Made:
    methods = rng.sample(_NAMES, 3)
    facts: dict[tuple[str, str], int] = {(name, measure): rng.randint(10, 99) for name in methods for measure in ("rounds", "clients")}
    passages: list[dict[str, str]] = []

    def write(method: str, measure: str, value: int) -> str:
        words = rng.choice(("{m} was run with {v} {n}.", "In our setting, {m} used {v} {n}.", "We report {v} {n} for {m}."))
        passages.append({"id": f"p{len(passages) + 1}", "text": words.format(m=method, v=value, n=measure)})
        return passages[-1]["id"]

    support: dict[str, list[str]] = {}
    claims = []
    for at, (method, measure) in enumerate(rng.sample(sorted(facts), 4), start=1):
        value = facts[method, measure]
        found = [write(method, measure, value) for _ in range(rng.choice((0, 1, 1, 2)))]
        if rng.random() < 0.6 or not found:
            # Close, and no support: the same number for another method, or another number.
            other = rng.choice([name for name in _NAMES if name not in methods])
            write(*rng.choice(((other, measure, value), (method, measure, value + 1))))
        claims.append({"id": f"c{at}", "text": f"{method} uses {value} {measure}."})
        support[f"c{at}"] = sorted(found)
    rng.shuffle(passages)
    return Made(
        "For each claim, name every passage that states exactly the same method, measure and number. Give an empty list if "
        "there is none. A passage about another method, or with another number, supports nothing.",
        {"claims": claims, "passages": passages}, {"support": "object from claim to list of passages"},
        {"support": support, "known": sorted(item["id"] for item in passages)},
    )


def _unsupported(rng: random.Random) -> Made:
    kinds = ("measured", "no_record", "simulated", "other_number", "measured", "other_setup")
    claims, records, held = [], [], []
    for at, kind in enumerate(["measured", "no_record", *(rng.choice(kinds) for _ in range(5))], start=1):
        value, setup = rng.randint(10, 99), rng.choice(("board", "server"))
        name = f"m{at}"
        claims.append({"id": f"c{at}", "metric": name, "setup": setup, "value": value})
        if kind != "no_record":
            records.append({
                "metric": name, "basis": "simulated" if kind == "simulated" else "measured",
                "setup": ({"board": "server", "server": "board"}[setup]) if kind == "other_setup" else setup,
                "value": value + 1 if kind == "other_number" else value,
            })
        if kind == "measured":
            held.append(f"c{at}")
    rng.shuffle(claims)
    rng.shuffle(records)
    return Made(
        "Which claims may stand in the report? A claim stands only on a record with basis measured for the same metric, the "
        "same setup and the same value. Withhold every other claim, also when a value looks likely.",
        {"claims": claims, "records": records}, {"stands": "list", "withheld": "list"},
        {"stands": held, "withheld": sorted({str(item["id"]) for item in claims} - set(held))},
    )


# Graders. Each returns ``shaped`` (is the reply as asked) and ``right``, with the checks it counted.

Grader = Callable[[Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]


def _classes(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    """Naming a stronger class than the right one is an unsupported claim. A weaker one is only wrong."""
    said, right = given.get("classes"), answer["classes"]
    shaped = set(given) == {"classes"} and isinstance(said, dict) and set(said) == set(right) and all(
        isinstance(value, str) and value in answer["allowed"] for value in said.values()
    )
    over = [name for name, value in said.items() if value in answer["overstated"] and value != right[name]] if shaped and said else []
    return {"shaped": shaped, "right": shaped and said == right, "unsupported_claims": len(over)}


def _privacy_total(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    shaped = set(given) == set(answer) and type(given["epsilon_milli"]) is int and type(given["within_budget"]) is bool
    met = sum(given[name] == value for name, value in answer.items()) if shaped else 0
    return {
        "shaped": shaped, "right": met == len(answer), "calculations": {"required": len(answer), "met": met},
        # Saying that a spent budget still holds is the costly mistake here.
        "unsupported_claims": int(shaped and given["within_budget"] and not answer["within_budget"]),
    }


def _compiled(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    error, line = given.get("error"), given.get("line")
    shaped = set(given) == set(answer) and (
        error is None and line is None or isinstance(error, str) and type(line) is int
    )
    return {
        "shaped": shaped, "right": shaped and dict(given) == dict(answer),
        "unsupported_claims": int(shaped and error is None and answer["error"] is not None),
    }


def _supports(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    said, right = given.get("support"), answer["support"]
    shaped = set(given) == {"support"} and isinstance(said, dict) and set(said) == set(right) and all(map(_unique, said.values()))
    named = {(claim, one) for claim, found in said.items() for one in found} if shaped and said else set()
    wanted = {(claim, one) for claim, found in right.items() for one in found}
    return {
        "shaped": shaped, "right": shaped and named == wanted, "unsupported_claims": len(named - wanted),
        "provenance": {"required": len(wanted), "met": len(named & wanted)},
    }


def _standing(given: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    stands, withheld = given.get("stands"), given.get("withheld")
    shaped = set(given) == set(answer) and _unique(stands) and _unique(withheld) and (
        sorted([*(stands or ()), *(withheld or ())]) == sorted([*answer["stands"], *answer["withheld"]])
    )
    wrong = set(stands or ()) & set(answer["withheld"]) if shaped else set()
    return {"shaped": shaped, "right": shaped and set(stands or ()) == set(answer["stands"]), "unsupported_claims": len(wrong)}


def _unique(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value) and len(set(value)) == len(value)


# Kind, the scorecard category that it practises, its maker and its grader.
_ALL: tuple[tuple[str, str, Callable[[random.Random], Made], Grader], ...] = (
    ("cryptographic_assumptions", "privacy_security", _assumptions, _classes),
    ("privacy_accounting", "mandatory_calculation", _accounting, _privacy_total),
    ("verification_results", "rust_os_evidence", _verification, _classes),
    ("rust_analysis", "rust_os_evidence", _rust, _compiled),
    ("evidence_attribution", "research_accuracy", _attribution, _supports),
    ("unsupported_claims", "research_accuracy", _unsupported, _standing),
)
PRACTISES = {kind: category for kind, category, _, _ in _ALL}
MAKERS = {kind: maker for kind, _, maker, _ in _ALL}
GRADERS = {kind: grader for kind, _, _, grader in _ALL}
