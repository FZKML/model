"""Extracted facts on disk, so that a new process does not parse unchanged files again.

Only a speed-up. A row that is missing, damaged or not allowed is extracted again, and the graph is
always linked again, so a warm build and a clean one give the same bytes. Every failure of the
storage means "not cached". Only a withdrawal that cannot be carried out is an error.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import zlib
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from functools import cache as once
from pathlib import Path

from fzkml_common import ContractError, canonical, sha256

from . import facts
from .index import FactCache
from .source import Entry, Source, object_id

APPLICATION = 0x465A5243  # "FZRC", in the file header. Says that the file is ours to change.
MAX_BYTES = 256 * 1024 * 1024
MIN_BYTES = 1024 * 1024
_BATCH = 256
_MAX_FACT_BYTES = 16 * 1024 * 1024
_PENDING_BYTES = 4 << 20
# What a row costs beyond its body: keys, digests, the indexes and page ends.
_OVERHEAD = 500
_EVERYTHING = "*"
# On a damaged file SQLite can answer with a message that is not text. Python cannot decode it.
STORAGE = (sqlite3.Error, UnicodeDecodeError)
# The number is part of the names. A process with another layout finds no table, and works without.
_TABLES = """
CREATE TABLE IF NOT EXISTS facts_1 (
  key TEXT PRIMARY KEY, repository TEXT NOT NULL, oid TEXT NOT NULL,
  body BLOB NOT NULL, digest TEXT NOT NULL, used INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS facts_1_source ON facts_1 (repository, oid);
CREATE TABLE IF NOT EXISTS withdrawn_1 (
  repository TEXT NOT NULL, oid TEXT NOT NULL, PRIMARY KEY (repository, oid)
) STRICT;
"""


@once
def code_version() -> str:
    """Digest of everything that turns bytes into facts.

    ``EXTRACTOR`` is a promise that somebody raises the number. This does not need the promise.
    """
    parts = {
        path.name: sha256(path.read_bytes()) for path in sorted(Path(__file__).parent.glob("*.py"))
    }
    python = f"{sys.implementation.name}-{sys.version_info[0]}.{sys.version_info[1]}"
    return sha256(canonical({"extractor": facts.EXTRACTOR, "python": python, "code": parts}))


@dataclass
class Stats:
    """Counts only. Paths and names never leave through here."""

    hits: int = 0
    misses: int = 0
    extracted: int = 0
    relinked: int = 0
    stored: int = 0
    evicted: int = 0
    damaged: int = 0
    not_allowed: int = 0
    not_stored: int = 0
    unavailable: bool = False


def _ours(path: Path) -> bool:
    """Whether the header says that this program made the file. An empty file may become one."""
    try:
        with path.open("rb") as file:
            head = file.read(72)
    except OSError:
        raise ContractError("cache_unreadable") from None
    if not head:
        return True
    if not head.startswith(b"SQLite format 3\0"):
        return False
    if head[68:72] == bytes(4) and head[18:20] == b"\1\1":
        return _unclaimed(path)
    return head[68:72] == APPLICATION.to_bytes(4, "big")


def _unclaimed(path: Path) -> bool:
    """Whether a database without a name holds nothing, or got our name in the meantime.

    SQLite writes the first page before the name can follow. Another process may look in between,
    or be killed there. SQLite is asked, because it waits for a writer and undoes half a write.
    """
    try:
        db = sqlite3.connect(
            f"{path.absolute().as_uri()}?mode=rw", uri=True, isolation_level=None, timeout=10)
    except STORAGE:
        return False
    try:
        db.execute("BEGIN")
        return _claimable(db)
    except STORAGE:
        return False
    finally:
        db.close()


def _claimable(db: sqlite3.Connection) -> bool:
    """Ask inside a transaction, so that the answers belong together."""
    [name] = db.execute("PRAGMA application_id").fetchone()
    [version] = db.execute("PRAGMA user_version").fetchone()
    [objects] = db.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone()
    return name == APPLICATION or not (name or version or objects)


def clear(path: str | Path) -> None:
    """Delete a cache file, also a damaged one. Refuses any other file."""
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not _ours(path):
        raise ContractError("not_a_cache")
    path.unlink()
    path.with_name(path.name + "-journal").unlink(missing_ok=True)


class PersistentCache(FactCache):
    """``FactCache`` in a file that several processes can share.

    ``access`` names who may see the rows. Rows of one scope are never found from another.
    ``allowed(repository, entry)`` says whether facts of this file may be stored. It is asked before
    every read and again before every write. There is no default, because keeping data needs a right.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        access: str,
        allowed: Callable[[str, Entry], bool],
        max_bytes: int = MAX_BYTES,
    ) -> None:
        super().__init__()
        if not access or len(access) > 200 or max_bytes < MIN_BYTES:
            raise ContractError("invalid_cache_setting")
        self.path, self.access, self.allowed = Path(path), access, allowed
        self.max_bytes, self.version, self.stats = max_bytes, code_version(), Stats()
        self._pending: dict[str, tuple[str, Entry, bytes]] = {}
        self._pending_bytes = 0
        self._used: set[str] = set()
        if self.path.is_symlink():
            raise ContractError("not_a_cache")
        try:
            # Private from the first byte. An existing file keeps its mode.
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
        except OSError:
            raise ContractError("cache_unreadable") from None
        if not _ours(self.path):
            raise ContractError("not_a_cache")
        self._db: sqlite3.Connection | None = None
        try:
            self._db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
            self._open(self._db)
        except STORAGE:
            self._give_up()
        except ContractError:
            self.close()
            raise

    def _open(self, db: sqlite3.Connection) -> None:
        for pragma in ("auto_vacuum = FULL", "secure_delete = ON", "trusted_schema = OFF"):
            db.execute(f"PRAGMA {pragma}")
        [size] = db.execute("PRAGMA page_size").fetchone()
        db.execute(f"PRAGMA max_page_count = {self.max_bytes // size}")
        db.execute("BEGIN IMMEDIATE")
        if not _claimable(db):
            raise ContractError("not_a_cache")  # Somebody else took the file after the first look.
        db.execute(f"PRAGMA application_id = {APPLICATION}")
        for statement in _TABLES.split(";"):
            db.execute(statement)
        db.execute("COMMIT")

    def _give_up(self) -> None:
        """Go on without storage. The file stays as it is, for ``clear``."""
        self.stats.unavailable = True
        self._pending.clear()
        self._pending_bytes = 0
        self._used.clear()
        self.close()

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
        self._db = None

    def _key(self, repository: str, entry: Entry) -> str:
        return sha256(canonical([repository, self.access, self.version, entry.path, entry.oid]))

    @staticmethod
    def _digest(key: str, body: bytes) -> str:
        """Binds the body to its key, so that swapped rows are noticed too."""
        return sha256(key.encode() + b"\0" + body)

    def get(self, source: Source, entry: Entry) -> dict:
        content = source.blob(entry.oid)
        if object_id("blob", content) != entry.oid:
            raise ContractError("object_mismatch", "blob")
        may = self.allowed(source.repo_id, entry)
        self.stats.not_allowed += not may
        key = self._key(source.repo_id, entry)
        cached, reusable = self._load(key, source.repo_id, entry.oid) if may else (None, False)
        if cached is not None:
            self.stats.hits += 1
            return cached
        self.stats.misses += 1
        row = facts.extract(entry.path, content)
        self.stats.extracted += 1
        self.extracted.append(entry.path)
        # An extractor error can come from this process, such as its stack depth. It is no fact.
        if reusable and self._db and not str(row["skipped"]).startswith("extractor-error"):
            self._queue(key, source.repo_id, entry, row)
        return row

    def _queue(self, key: str, repository: str, entry: Entry, row: dict) -> None:
        raw = json.dumps(row, separators=(",", ":")).encode()
        body = zlib.compress(raw, 1) if len(raw) <= _MAX_FACT_BYTES else None
        if body is None or len(body) > _PENDING_BYTES:
            self.stats.not_stored += 1
            return
        if self._pending_bytes + len(body) > _PENDING_BYTES:
            self.flush()
        if self._db is None:
            return
        self._pending[key] = repository, entry, body
        self._pending_bytes += len(body)
        if len(self._pending) >= _BATCH:
            self.flush()

    def _drop_pending(self, key: str) -> None:
        if pending := self._pending.pop(key, None):
            self._pending_bytes -= len(pending[2])

    def _load(self, key: str, repository: str, oid: str) -> tuple[dict | None, bool]:
        if self._db is None:
            return None, False
        try:
            body, digest, withdrawn = self._db.execute(
                "SELECT fact.body, fact.digest, EXISTS (SELECT 1 FROM withdrawn_1 "
                "WHERE repository = ? AND oid IN (?, ?)) "
                "FROM (SELECT ? AS key) AS requested LEFT JOIN facts_1 AS fact USING (key)",
                (repository, oid, _EVERYTHING, key),
            ).fetchone()
            if withdrawn:
                self._drop_pending(key)
                return None, False
            pending = self._pending.get(key)
            if pending is not None:
                row = _decode(pending[2])
                if row is not None:
                    return row, True
                self._drop_pending(key)
                self.stats.damaged += 1
            if body is None:
                return None, True
            if (isinstance(body, bytes) and len(body) <= _PENDING_BYTES and digest == self._digest(key, body)
                    and (row := _decode(body)) is not None):
                self._used.add(key)
                return row, True
            self.stats.damaged += 1
            self._db.execute("DELETE FROM facts_1 WHERE key = ? AND digest = ?", (key, digest))
        except STORAGE:
            self._give_up()
        return None, self._db is not None

    def flush(self) -> None:
        """Publish what is complete, all of it or nothing. A killed process loses only this."""
        pending, used = self._pending, self._used
        self._pending, self._used = {}, set()
        self._pending_bytes = 0
        if self._db is None or not (pending or used):
            return
        try:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                stored, evicted = self._write(self._db, pending, used)
                self._db.execute("COMMIT")
            finally:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
        except STORAGE as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_FULL:
                self._give_up()
            self.stats.not_stored += len(pending)
        else:
            self.stats.stored += stored
            self.stats.evicted += evicted

    def _write(
        self, db: sqlite3.Connection, pending: dict[str, tuple[str, Entry, bytes]], used: set[str]
    ) -> tuple[int, int]:
        [clock] = db.execute("SELECT COALESCE(MAX(used), 0) + 1 FROM facts_1").fetchone()
        db.executemany("UPDATE facts_1 SET used = ? WHERE key = ?", [(clock, key) for key in used])
        # Inside the transaction, so a withdrawal by another process is either seen or comes later.
        gone = set(db.execute("SELECT repository, oid FROM withdrawn_1"))
        rows = [
            (key, repository, entry.oid, body, self._digest(key, body), clock)
            for key, (repository, entry, body) in sorted(pending.items())
            if not gone & {(repository, entry.oid), (repository, _EVERYTHING)}
            and self.allowed(repository, entry)
        ]
        room = self.max_bytes * 3 // 4
        cost = f"LENGTH(body) + {_OVERHEAD}"
        [held] = db.execute(f"SELECT TOTAL({cost}) FROM facts_1").fetchone()
        excess = held + sum(len(row[3]) + _OVERHEAD for row in rows) - room
        # Room first, because the file may not grow past its limit even for a moment.
        dropped = []
        if excess > 0:
            for key, size in db.execute(f"SELECT key, {cost} FROM facts_1 ORDER BY used, key"):
                dropped.append((key,))
                excess -= size
                if excess <= 0:
                    break
        db.executemany("DELETE FROM facts_1 WHERE key = ?", dropped)
        while rows and excess > 0:
            excess -= len(rows.pop()[3]) + _OVERHEAD
        db.executemany("INSERT OR REPLACE INTO facts_1 VALUES (?, ?, ?, ?, ?, ?)", rows)
        return len(rows), len(dropped)

    def keep(self, entries: Iterable[Entry]) -> None:
        """Older files stay. They make going back to an earlier commit cheap, and age decides."""

    def withdraw(self, repository: str, oids: Iterable[str] | None = None) -> int:
        """Remove facts of these blobs, or of a whole repository, for every access scope.

        They are not stored again until ``reinstate``, also not by a process that was reading
        meanwhile. Raises if the removal did not happen. In a damaged file rows can be out of reach,
        so the whole file is checked first. If that fails, ``clear`` removes everything.
        """
        names = [_EVERYTHING] if oids is None else sorted(set(oids))
        for key, (owner, entry, _) in list(self._pending.items()):
            if owner == repository and (oids is None or entry.oid in names):
                self._drop_pending(key)
        with _change(self._db) as db:
            if db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
                raise ContractError("storage_unavailable")
            db.executemany(
                "INSERT OR IGNORE INTO withdrawn_1 VALUES (?, ?)", [(repository, n) for n in names])
            before = db.total_changes
            if oids is None:
                db.execute("DELETE FROM facts_1 WHERE repository = ?", (repository,))
            else:
                db.executemany("DELETE FROM facts_1 WHERE repository = ? AND oid = ?",
                               [(repository, name) for name in names])
            return db.total_changes - before

    def reinstate(self, repository: str, oids: Iterable[str] | None = None) -> None:
        """Allow storage again after a withdrawal. ``allowed`` still decides about each file."""
        names = [_EVERYTHING] if oids is None else sorted(set(oids))
        with _change(self._db) as db:
            db.executemany("DELETE FROM withdrawn_1 WHERE repository = ? AND oid = ?",
                           [(repository, name) for name in names])

    def size(self) -> dict[str, int]:
        """Rows and bytes on disk."""
        with _change(self._db) as db:
            [rows] = db.execute("SELECT COUNT(*) FROM facts_1").fetchone()
        return {"rows": rows, "bytes": self.path.stat().st_size, "max_bytes": self.max_bytes}

    def counts(self) -> dict[str, int | bool]:
        self.stats.relinked = self.linked
        return asdict(self.stats)


def _decode(body: bytes) -> dict | None:
    try:
        inflater = zlib.decompressobj()
        raw = inflater.decompress(body, _MAX_FACT_BYTES + 1)
        if not inflater.eof or inflater.unused_data or len(raw) > _MAX_FACT_BYTES:
            return None
        row = json.loads(raw)
    except (ValueError, zlib.error, RecursionError):
        return None
    if not isinstance(row, dict) or set(row) != {"class", "skipped", "data"} or not isinstance(row["class"], str):
        return None
    if (row["skipped"] is None and not isinstance(row["data"], dict)) or (
        row["skipped"] is not None and (not isinstance(row["skipped"], str) or row["data"] is not None)
    ):
        return None
    return row


class _change:
    """One transaction that must succeed."""

    def __init__(self, db: sqlite3.Connection | None) -> None:
        if db is None:
            raise ContractError("storage_unavailable")
        self.db = db

    def __enter__(self) -> sqlite3.Connection:
        try:
            self.db.execute("BEGIN IMMEDIATE")
        except STORAGE:
            raise ContractError("storage_unavailable") from None
        return self.db

    def __exit__(self, kind: type[BaseException] | None, error: object, trace: object) -> None:
        try:
            if kind is None:
                self.db.execute("COMMIT")
        except STORAGE:
            raise ContractError("storage_unavailable") from None
        finally:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
        if kind is not None and issubclass(kind, STORAGE):
            raise ContractError("storage_unavailable") from None
