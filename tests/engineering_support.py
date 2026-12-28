"""The example world of engineering_query, with changes, and a check of citations that shares no code."""

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from engineering_query import World
from engineering_query.demo import CORE, OS, WORLD, request
from fzkml_common import ContractError, Record, sha256
from retrieval import Access

CANARY = "zebrafinch"
SUM, TOTAL = f"{CORE}#item:calc::checked_sum", f"{CORE}#item:calc::total"


def data() -> Any:
    return json.loads(WORLD.read_bytes())


def put(world: Any, path: str, lines: list[str] | None, revision: str = "r1", repository: str = CORE) -> None:
    """Set one file in one revision. Later revisions inherit it unless they set it themselves."""
    repo = next(row for row in world["repositories"] if row["id"] == repository)
    files = next(row for row in repo["revisions"] if row["name"] == revision)["files"]
    files[:] = [row for row in files if row["path"] != path] + [{"path": path, "lines": lines}]


def lines_of(world: Any, path: str, revision: str = "r1", repository: str = CORE) -> list[str]:
    found: list[str] | None = None
    for row in next(r for r in world["repositories"] if r["id"] == repository)["revisions"]:
        for item in row["files"]:
            if item["path"] == path:
                found = item["lines"]
        if row["name"] == revision:
            break
    return list(found or [])


class _Listed(Access):
    """Reads the grants of the world as they are, without the signed records behind them."""

    grants: dict[str, list[Record]]

    def permitted(self, operation: str, identities: Iterable[str], now: str) -> dict[str, str]:
        found = {}
        for key in sorted(set(identities)):
            rows = [grant["payload"] for grant in self.grants.get(key, [])]
            if any(row["effect"] == "prohibit" or row["status"] != "active" for row in rows):
                continue
            if any(
                operation in row["operations"] and self.principal in row["principals"]
                and self.purpose in row["purposes"] and row["not_before"] <= now < row["expires_at"]
                for row in rows
            ):
                found[key] = sha256(key.encode())
        return found

    @contextmanager
    def hold(self, operations: Iterable[str], identities: Iterable[str], now: str) -> Iterator[None]:
        wanted = set(identities)
        if any(set(self.permitted(name, wanted, now)) != wanted for name in operations):
            raise ContractError("context_not_permitted")
        yield


class ListedWorld(World):
    """The world without the rights engine (#9), which takes most of the time of a question.

    Only for tests of what an answer contains. Whoever may read what, and when that ends, is
    tested with the real engine, and so is every question of the demonstration.
    """

    def _record(self, payload: dict[str, Any], name: str, previous: Record | None) -> Record:
        return {"payload": payload, "envelope": {"subject": {"id": name}}}

    def access(self, destination: str = "reader", now: str | None = None) -> Access:
        session = self.data["session"]
        access = _Listed(self.rights, session["principal"], session["purpose"], session["audience"], ())
        access.grants = self.grants
        return access


class Asker:
    kind: type[World] = World

    def __init__(self, change: Callable[[Any], None] = lambda world: None) -> None:
        content = data()
        change(content)
        self.world = self.kind(content)
        self.access = self.world.access()

    def ask(
        self, question: str, symbol: str | None, core: str = "r1", base: str | None = None,
        access: Access | None = None, **changes: Any,
    ) -> Record:
        asked = request(self.world, question, symbol, core, base, **changes)
        return self.world.engine.ask(access or self.access, asked, self.world.now)

    def alone(self, core: str = "r1", base: str | None = None) -> list[dict[str, Any]]:
        """Core without the operating system."""
        return request(self.world, "definition", "x", core, base)["repositories"][:1]


class Quick(Asker):
    """See ``ListedWorld`` for when this is allowed."""

    kind = ListedWorld


def outcome(answer: Record) -> tuple[str, str]:
    return answer["payload"]["status"], answer["envelope"]["decision"]["reasons"][0]


def items(answer: Record, role: str) -> dict[str, dict[str, Any]]:
    """Items of one role by the short name of their subject."""
    rows = [item for item in answer["payload"]["items"] if item["role"] == role]
    found = {item["subject"].split("#")[-1]: item for item in rows}
    assert len(found) == len(rows)
    return found


def findings(answer: Record) -> set[str]:
    return {row["code"] for row in answer["payload"]["findings"]}


def misquoted(answer: Record, world: Any) -> list[str]:
    """Citations that the world's own files do not bear out. Hashes are computed here, by hand."""
    wrong = []
    revisions = {(row["repository"], row["commit"]) for row in answer["payload"]["revisions"]}
    for item in answer["payload"]["items"]:
        cited = item["citation"]
        texts = [
            "".join(f"{line}\n" for line in lines_of(world, cited["path"], row["name"], repo["id"])).encode()
            for repo in world["repositories"] if repo["id"] == cited["repository"]
            for row in repo["revisions"]
        ]
        text = next((t for t in texts if hashlib.sha1(b"blob %d\0" % len(t) + t).hexdigest() == cited["blob"]), None)
        if text is None or (cited["repository"], cited["commit"]) not in revisions:
            wrong.append(item["subject"])
            continue
        first, last = cited["span"]
        quoted = "\n".join(text.decode().removesuffix("\n").split("\n")[first - 1 : last])
        if not quoted or "sha256:" + hashlib.sha256(quoted.encode()).hexdigest() != cited["lines"]:
            wrong.append(item["subject"])
        elif item["text"] not in (None, quoted):
            wrong.append(item["subject"])
    return wrong


__all__ = ["CANARY", "CORE", "OS", "SUM", "TOTAL", "Asker", "Quick", "data", "findings", "items", "lines_of",
           "misquoted", "outcome", "put", "request"]
