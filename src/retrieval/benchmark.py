"""Retrieval on invented repositories of growing size, with known answers and every citation recomputed.

python -m retrieval.benchmark 200 1000 4000

The generator knows where each answer is, so nobody chose the questions after seeing results. Its
wording is regular, which makes it easier than real text. Compare sizes and changes with it, and do
not read its scores as performance on real questions.
"""

import argparse
import hashlib
import json
import random
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

from fzkml_common import ContractError, Record, sha256
from policy import RightsEngine
from repo_index import MemorySource, RefTracker
from repo_index import build as build_index

from . import Access, Corpus, Query, Service
from .alike import load

CORE, OS = "example.invalid/synthetic/core", "example.invalid/synthetic/os"
NOW, ACTOR = "2030-01-01T00:00:00Z", {"id": "worker:retriever", "role": "retriever"}
CANARY = "zebrafinch"
PER_FILE = 20
# ``other_words`` asks for the same rule with words that the rule does not use.
KINDS = (
    "exact_symbol", "specification", "other_words", "cross_repository", "revision", "contradiction",
    "insufficient", "restricted", "withdrawn",
)
_VERBS = ["clip", "scale", "round", "fold", "pack", "seal", "open", "merge", "split", "check", "bound", "mask"]
_NOUNS = ["share", "gradient", "proof", "witness", "frame", "page", "counter", "nonce", "batch", "model", "vector", "key"]
_KINDS = ["early", "late", "outer", "inner", "sparse", "dense", "local", "shared", "signed", "plain", "upper", "lower"]


class Grants(Access):
    """Stand-in for the rights engine (#9), which takes seconds per question at these sizes.

    It denies what was never granted or was withdrawn, and raises the epoch as the engine does.
    ``tests/test_retrieval.py`` checks the same behaviour with the real engine.
    """

    def __init__(self, allowed: Iterable[str]) -> None:
        store = SimpleNamespace(epoch=0)
        engine = cast(RightsEngine, SimpleNamespace(store=store))
        super().__init__(engine, "worker:reader", "internal_research", "organization", ())
        self.allowed = set(allowed)

    def withdraw(self, identity: str) -> None:
        self.allowed.discard(identity)
        self.engine.store.epoch += 1

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        return {key: sha256(key.encode()) for key in sorted(set(identities) & self.allowed)}

    @contextmanager
    def hold(self, operations: Iterable[str], identities: Iterable[str], now: str) -> Iterator[None]:
        if not set(identities) <= self.allowed:
            raise ContractError("context_not_permitted")
        yield


@dataclass(frozen=True)
class Question:
    kind: str
    text: str
    expected: tuple[tuple[str, str, str], ...]
    """Repository, path and a line that the passage must hold. Without one it must abstain."""


@dataclass
class World:
    """Files of two repositories at two revisions, and questions whose answers are known."""

    size: int
    seed: int = 7
    files: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    questions: list[Question] = field(default_factory=list)
    withdrawn: str = ""

    def __post_init__(self) -> None:
        draw = random.Random(self.seed)
        core: dict[str, str] = {"Cargo.toml": '[package]\nname = "core"\n'}
        after, modules, names = dict(core), [], []
        for start in range(0, self.size, PER_FILE):
            module, old, new = f"part{start // PER_FILE}", [], []
            for number in range(start, min(start + PER_FILE, self.size)):
                verb, kind, noun = (draw.choice(words) for words in (_VERBS, _KINDS, _NOUNS))
                name = f"{verb}_{kind}_{noun}_{number}"
                names.append((name, module, number))
                head = f"/// Used to {verb} the {kind} {noun}.\npub fn {name}(x: u64) -> u64 {{\n"
                old.append(f"{head}    x + {number}\n}}\n")
                # Every tenth function differs in the second revision.
                new.append(f"{head}    x + {number + (100_000 if number % 10 == 0 else 0)}\n}}\n")
            modules.append(f"pub mod {module};")
            core[f"src/{module}.rs"], after[f"src/{module}.rs"] = "\n".join(old), "\n".join(new)
        core["src/lib.rs"] = after["src/lib.rs"] = "\n".join(modules) + "\n"
        rules, sums = [], []
        for number in range(max(4, self.size // PER_FILE)):
            word = _word(draw)
            rules.append((word, number))
            text = f"# Rule {number}\n\nEvery {word} must stay below {number + 3} units.\n"
            core[f"specs/rule{number}.md"] = after[f"specs/rule{number}.md"] = text
        for number in range(4):
            word = _word(draw)
            sums.append((word, number))
            for side, value in (("a", 10 + number), ("b", 50 + number)):
                text = f"# Report {side}{number}\n\nThe measured {word} loss is {value} percent.\n"
                core[f"docs/{side}{number}.md"] = after[f"docs/{side}{number}.md"] = text
        core["src/secret.rs"] = after["src/secret.rs"] = (
            f"/// {CANARY} budget.\npub fn {CANARY}_budget() -> u64 {{\n    41\n}}\n"
        )
        shared = draw.sample(names, min(8, len(names)))
        system = {"Cargo.toml": '[package]\nname = "system"\n', "src/lib.rs": "".join(
            f"/// The kernel's own copy.\npub fn {name}(x: u64) -> u64 {{\n    x\n}}\n\n"
            for name, _, _ in shared
        )}
        self.files = {(CORE, "r1"): core, (CORE, "r2"): after, (OS, "r1"): system}
        only = [row for row in names if row not in shared and row[2] % 10]
        gone, *some = draw.sample(only, min(13, len(only)))
        self.withdrawn = f"src/{gone[1]}.rs"

        def ask(kind: str, text: str, *expected: tuple[str, str, str]) -> None:
            self.questions.append(Question(kind, text, expected))

        for name, module, _ in some:
            if module != gone[1]:
                ask("exact_symbol", f"Where is {name} defined?", (CORE, f"src/{module}.rs", f"fn {name}("))
        for word, number in draw.sample(rules, min(8, len(rules))):
            place = (CORE, f"specs/rule{number}.md", f"below {number + 3} units")
            ask("specification", f"What must every {word} stay below?", place)
            ask("other_words", f"Which limit applies to {word}?", place)
        for name, module, _ in shared:
            ask("cross_repository", f"Which repositories define {name}?",
                (CORE, f"src/{module}.rs", f"fn {name}("), (OS, "src/lib.rs", f"fn {name}("))
        for name, module, number in [row for row in names if row[2] % 10 == 0 and row not in shared][:8]:
            ask("revision", f"What does {name} return?", (CORE, f"src/{module}.rs", f"x + {number}"))
        for word, number in sums:
            ask("contradiction", f"How large is the measured {word} loss?",
                (CORE, f"docs/a{number}.md", f"is {10 + number} percent"),
                (CORE, f"docs/b{number}.md", f"is {50 + number} percent"))
        for number in range(4):
            ask("insufficient", f"Where is {_word(draw)}_{number} defined?")
            ask("insufficient", f"Why does {_word(draw)} {_word(draw)} matter?")
        ask("restricted", f"Where is {CANARY}_budget defined?")
        ask("restricted", f"What is the {CANARY} budget?")
        ask("withdrawn", f"Where is {gone[0]} defined?")


def _word(draw: random.Random) -> str:
    """A word that occurs nowhere else."""
    return "".join(draw.choice(pair) for pair in ("bdgkmprtvz", "aeiou") * 4)


class Desk:
    """One corpus and service per revision of Core, as ``Corpus`` holds one commit per repository."""

    def __init__(self, world: World, revision: str, alike: bool = False) -> None:
        self.corpus, refs = Corpus(), RefTracker()
        self.identity: dict[tuple[str, str], str] = {}
        self.sources: dict[str, MemorySource] = {}
        self.index_seconds = 0.0
        for name, at in ((CORE, revision), (OS, "r1")):
            source = self.sources[name] = MemorySource(name, world.files[name, at])
            known = {
                entry.path: "source:git_blob:" + sha256(f"{name}/{entry.path}@{entry.oid}".encode())[7:]
                for entry in source.entries
            }
            self.identity |= {(name, path): key for path, key in known.items()}
            start = time.perf_counter()
            self.corpus.add(build_index(source), source.blob, known.get)
            self.index_seconds += time.perf_counter() - start
            refs.observe(name, "main", source.commit, set())
        self.service = Service(self.corpus, refs, ACTOR, alike=load() if alike else {})
        self.access = Grants(key for (_, path), key in self.identity.items() if path != "src/secret.rs")

    def ask(self, text: str, lexical_only: bool = False) -> Record:
        pins = {name: source.commit for name, source in self.sources.items()}
        return self.service.retrieve(self.access, Query(text, pins, lexical_only=lexical_only), NOW)


def misquoted(desk: Desk, pack: Record) -> int:
    """Passages whose citation the files do not bear out. Shares no code with retrieval."""
    wrong = 0
    for passage in pack["payload"]["passages"]:
        cited = passage["citation"]
        source = desk.sources[cited["repository"]]
        found = [entry for entry in source.entries if entry.path == cited["path"]]
        body = source.blob(found[0].oid) if found else b""
        blob = hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest()
        first, last = cited["span"]
        lines = "\n".join(body.decode().split("\n")[first - 1 : last])
        same = (source.commit, source.tree, blob) == (cited["commit"], cited["tree"], cited["blob"])
        wrong += not (same and lines and passage["text"].rstrip("\n") == lines.rstrip("\n"))
    return wrong


def _holds(pack: Record, place: tuple[str, str, str]) -> bool:
    return any(
        (row["citation"]["repository"], row["citation"]["path"]) == place[:2] and place[2] in row["text"]
        for row in pack["payload"]["passages"]
    )


def measure(size: int, seed: int = 7, lexical_only: bool = False, alike: bool = False) -> dict[str, Any]:
    """Answers found, false answers, wrong citations, leaks and times for one corpus size."""
    world = World(size, seed)
    desk, later = Desk(world, "r1", alike), Desk(world, "r2", alike)
    rows = {kind: {"asked": 0, "right": 0} for kind in KINDS}
    citations = wrong = leaks = 0
    cold, warm = [], []
    secret = desk.identity[CORE, world.withdrawn]

    def look(on: Desk, text: str, times: list[float]) -> Record:
        nonlocal citations, wrong, leaks
        start = time.perf_counter()
        pack = on.ask(text, lexical_only)
        times.append(time.perf_counter() - start)
        citations += len(pack["payload"]["passages"])
        wrong += misquoted(on, pack)
        shown = {row["source"] for row in pack["payload"]["passages"]}
        leaks += CANARY in json.dumps(pack) or not shown <= on.access.allowed
        return pack

    for question in world.questions:
        if question.kind == "withdrawn":
            continue
        pack = look(desk, question.text, cold)
        again = look(desk, question.text, warm)
        right = all(_holds(pack, place) for place in question.expected) and (
            bool(question.expected) == bool(pack["payload"]["passages"])
        ) and again["payload"] == pack["payload"]
        if question.kind == "revision":  # The second revision must give its own text, not the first.
            repo, path, line = question.expected[0]
            new = look(later, question.text, cold)
            changed = f"x + {int(line.removeprefix('x + ')) + 100_000}"
            right = right and _holds(new, (repo, path, changed)) and not _holds(new, (repo, path, line + "\n"))
        rows[question.kind]["asked"] += 1
        rows[question.kind]["right"] += right
    [last] = [question for question in world.questions if question.kind == "withdrawn"]
    before = look(desk, last.text, cold)
    desk.access.withdraw(secret)  # The ranking for this very question is in the cache now.
    after = look(desk, last.text, cold)
    rows["withdrawn"] = {
        "asked": 1,
        "right": int(bool(before["payload"]["passages"]) and not after["payload"]["passages"]),
    }
    return {
        "symbols": size,
        "files": sum(len(source.entries) for source in desk.sources.values()),
        "passages_indexed": len(desk.corpus.chunks),
        "index_seconds": round(desk.index_seconds, 3),
        "question_ms": {"first": _middle(cold), "repeated": _middle(warm)},
        "citations": citations,
        "citations_wrong": wrong,
        "leaks": leaks,
        "kinds": rows,
    }


def _middle(seconds: list[float]) -> float:
    return round(sorted(seconds)[len(seconds) // 2] * 1000, 2)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m retrieval.benchmark", description=__doc__)
    parser.add_argument("sizes", nargs="*", type=int, default=[200, 1000, 4000])
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--lexical-only", action="store_true")
    parser.add_argument("--alike", action="store_true", help="with the word list of alike.py")
    options = parser.parse_args()
    for size in options.sizes:
        print(json.dumps(measure(size, options.seed, options.lexical_only, options.alike)))


if __name__ == "__main__":
    main()
