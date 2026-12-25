"""Record each page of a walk, so that it can resume and can show whether it saw everything."""

import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, sha256

from .catalogue import Item, Page, Provider

_SCHEMA = """
CREATE TABLE IF NOT EXISTS run (id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS pages (
  container TEXT NOT NULL, position INTEGER NOT NULL, token TEXT NOT NULL, body BLOB NOT NULL,
  digest TEXT NOT NULL, PRIMARY KEY (container, position), UNIQUE (container, token)
) STRICT;
CREATE TABLE IF NOT EXISTS items (object TEXT PRIMARY KEY, body BLOB NOT NULL, digest TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS failures (container TEXT PRIMARY KEY, code TEXT NOT NULL) STRICT;
"""


class Journal:
    """A provider that answers from its own notes first. Private: it holds object ids and names.

    One file belongs to one walk. After an interruption, walk again with the same file: pages already
    received are not requested again, so a changed folder cannot mix two listings. File contents are not
    kept and are read again. For a later walk, use a new file.
    """

    def __init__(self, provider: Provider, path: str | Path, run: str) -> None:
        self.provider = provider
        self.name = provider.name
        self.db = sqlite3.connect(str(path), isolation_level=None)
        try:
            self.db.executescript(_SCHEMA)
            name = canonical([provider.name, run]).decode()
            self.db.execute("INSERT OR IGNORE INTO run VALUES (1, ?)", (name,))
            if self.db.execute("SELECT name FROM run").fetchone()[0] != name:
                raise ContractError("run_mismatch")
        except sqlite3.DatabaseError:
            self.db.close()
            raise ContractError("journal_corrupt") from None
        except ContractError:
            self.db.close()
            raise

    def close(self) -> None:
        self.db.close()

    def page(self, container: str, token: str | None) -> Page:
        # A first page has no token. The prefix keeps it apart from a token that is empty.
        key = "" if token is None else f"t{token}"
        found = self._load(
            "SELECT body, digest FROM pages WHERE container = ? AND token = ?", (container, key),
            [container, key],
        )
        if found is not None:
            return Page(tuple(map(_item, found["items"])), found["next_token"], found["complete"])
        try:
            page = self.provider.page(container, token)
        except ContractError as error:
            self.db.execute("INSERT OR REPLACE INTO failures VALUES (?, ?)", (container, error.code))
            raise
        body = canonical(_plain(page))
        self.db.execute(
            "INSERT INTO pages SELECT ?, 1 + count(*), ?, ?, ? FROM pages WHERE container = ?",
            (container, key, body, _digest([container, key], body), container),
        )
        self.db.execute("DELETE FROM failures WHERE container = ?", (container,))
        return page

    def item(self, object: str) -> Item:
        found = self._load("SELECT body, digest FROM items WHERE object = ?", (object,), [object])
        if found is not None:
            return _item(found)
        item = self.provider.item(object)
        body = canonical(_plain(item))
        self.db.execute("INSERT INTO items VALUES (?, ?, ?)", (object, body, _digest([object], body)))
        return item

    def read(self, object: str, revision: str) -> bytes:
        return self.provider.read(object, revision)

    def receipt(self, catalogue: dict[str, Any]) -> dict[str, Any]:
        """For each folder: how many pages and items arrived, and whether the listing ended cleanly.

        Needs the catalogue of this same walk, because only a walk that ended has one. It must name
        exactly the files that the pages do.
        """
        folders: list[dict[str, Any]] = []
        files: set[tuple[str, str, str]] = set()
        nested: set[str] = {
            item.object for (name,) in self.db.execute("SELECT object FROM items").fetchall()
            if (item := self.item(name)).kind == "folder"
        }
        failures = dict(self.db.execute("SELECT container, code FROM failures").fetchall())
        listed = {row[0] for row in self.db.execute("SELECT DISTINCT container FROM pages")}
        for container in sorted(listed | failures.keys()):
            tokens = [row[0] for row in self.db.execute(
                "SELECT token FROM pages WHERE container = ? ORDER BY position", (container,)
            )]
            pages = [self.page(container, token[1:] if token else None) for token in tokens]
            objects = [item.object for page in pages for item in page.items]
            for item in (item for page in pages for item in page.items):
                if item.kind == "folder":
                    nested.add(item.object)
                elif item.kind != "shortcut":
                    files.add((container, item.object, item.revision))
            following = [None if page.next_token is None else f"t{page.next_token}" for page in pages]
            if container in failures:
                reason = failures[container]
            elif not all(page.complete for page in pages):
                reason = "provider_incomplete"
            elif tokens[0] != "" or following[:-1] != tokens[1:] or following[-1] is not None:
                reason = "listing_unfinished"
            elif len(set(objects)) != len(objects):
                reason = "item_repeated"  # The folder changed while it was listed.
            else:
                reason = "listing_ended"
            folders.append({
                "container": container, "pages": len(pages), "items": len(objects), "reason": reason,
                "complete": reason == "listing_ended",
                "digest": sha256(canonical([_plain(page) for page in pages])),
            })
        rows = catalogue["occurrences"]
        direct = {(row["parent"], row["object"], row["revision"]) for row in rows if row["via"] == "direct"}
        if direct != files or not {row["parent"] for row in rows} <= listed or (
            {row["provider"] for row in rows} - {self.name}
        ):
            raise ContractError("catalogue_mismatch")
        # A gap at a file concerns its content. Any other may hide a folder, except a loop.
        places = {row["place"] for row in rows}
        unlisted = any(
            gap["where"] not in places and gap["code"] != "shortcut_loop" for gap in catalogue["gaps"]
        )
        return {
            "schema_version": "1.0.0", "catalogue": sha256(canonical(catalogue)), "folders": folders,
            "complete": bool(folders) and not unlisted and nested <= listed
            and all(folder["complete"] for folder in folders),
        }

    def _load(self, query: str, values: tuple[str, ...], scope: list[str]) -> Any:
        row = self.db.execute(query, values).fetchone()
        if row is None:
            return None
        if _digest(scope, row[0]) != row[1]:
            raise ContractError("journal_corrupt")
        return json.loads(row[0])


def _plain(value: Item | Page) -> Any:
    """Without tuples, which canonical JSON refuses."""
    return json.loads(json.dumps(asdict(value)))


def _digest(scope: list[str], body: bytes) -> str:
    return sha256(canonical(scope) + b"\n" + body)


def _item(value: dict[str, Any]) -> Item:
    source = value["export_of"]
    return Item(**{**value, "export_of": tuple(source) if source else None})
