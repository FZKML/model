"""Facts on disk (#160): a warm start and a clean build agree, whatever happens to the file."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from random import Random
from unittest.mock import MagicMock, patch

from support import ContractTest

from fzkml_common import canonical
from repo_index import (
    FactCache,
    MemorySource,
    RefTracker,
    build,
    compare,
    refresh,
    selection,
    stale_keys,
)
from repo_index import cache as module
from repo_index.cache import MIN_BYTES, PersistentCache, clear
from repo_index.cache_benchmark import files as many

CORE, OS = "example.invalid/synthetic/core", "example.invalid/synthetic/os"
SRC = Path(__file__).parents[1] / "src"
FILES = {
    "Cargo.toml": '[package]\nname = "calc"\nversion = "0.1.0"\n[features]\nfast = []\n',
    "src/lib.rs": 'pub mod part;\npub fn bump(x: u64) -> u64 { part::add(x) }\n'
                  '#[cfg(feature = "fast")]\npub fn quick() {}\n',
    "src/part.rs": "/// Adds.\npub fn add(x: u64) -> u64 {\n    x + 1\n}\n",
    "src/secret.rs": "pub fn zebrafinch() {}\n",
    "tests/t.rs": "#[test]\nfn bumps() { assert_eq!(calc::bump(1), 2); }\n",
    "docs/a.md": "# Notes\n\nSee `bump`.\n",
}
CHILD = """
import json, sys
sys.path[:0] = [sys.argv[1]]
from repo_index import MemorySource, build, selection
from repo_index.cache import PersistentCache
job = json.load(sys.stdin)
cache = PersistentCache(job["path"], access="team", allowed=lambda repository, entry: True)
found = []
for files in job["trees"]:
    index = build(MemorySource(job["repo"], files), selection(job["features"]), cache)
    found.append(index.digest)
print(json.dumps({"digests": found, "counts": cache.counts()}))
"""


def everyone(repository, entry):
    return True


class CacheTest(ContractTest):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name, "facts.db")

    def cache(self, access="team", allowed=everyone, **options):
        found = PersistentCache(self.path, access=access, allowed=allowed, **options)
        self.addCleanup(found.close)
        return found

    def build(self, files=FILES, chosen=None, repo=CORE, **options):
        """One build with a cache object of its own, checked against a clean one."""
        cache, source = self.cache(**options), MemorySource(repo, files)
        index = build(source, chosen, cache)
        self.assertEqual(canonical(index.document), canonical(build(source, chosen).document))
        return cache.counts()

    def start(self, trees, features=None, repo=CORE):
        child = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(SRC)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        child.stdin.write(json.dumps(
            {"path": str(self.path), "trees": trees, "features": features or {}, "repo": repo}))
        child.stdin.close()
        self.addCleanup(child.stdout.close)
        return child

    def finish(self, child):
        out = json.loads(child.stdout.read())
        self.assertEqual(child.wait(), 0)
        return out


class SameIndex(CacheTest):
    def test_batch_symbol_queries_match_scalar_priority_and_order(self):
        index = build(MemorySource(CORE, FILES | {"src/x.py": "def bump(): pass\n"}))
        queries = ["bump", "calc::bump", "", "x.bump", "bump", "part::add", "missing", "add", "tests.t.bumps"]
        self.assertEqual(list(index.find_many(queries)), list(dict.fromkeys(queries)))
        self.assertEqual(index.find_many(iter(queries)), {name: index.find(name) for name in queries})
        self.assertEqual(index.find_many(["add"]), {"add": index.find("add")})
        self.assertEqual(index.find_many([]), {})

    def test_every_kind_of_change_in_a_new_process(self):
        """The rows are what a fresh process reads. `extracted` is what the cache did not save."""
        changed = FILES | {"src/part.rs": FILES["src/part.rs"].replace("+ 1", "+ 2")}
        renamed = FILES | {
            name: FILES[name].replace("add(", "plus(") for name in ("src/part.rs", "src/lib.rs")}
        moved = {("src/other.rs" if k == "src/part.rs" else k): v.replace("part", "other") for k, v in FILES.items()}
        deleted = {k: v for k, v in FILES.items() if k != "tests/t.rs"}
        fast = {"calc": ["fast"]}
        for name, tree, features, extracted in (
            ("first", FILES, {}, 6), ("unchanged", FILES, {}, 0), ("edited", changed, {}, 1),
            ("rename", renamed, {}, 2), ("moved", moved, {}, 2), ("deleted", deleted, {}, 0),
            ("feature on", FILES, fast, 0), ("rewound", FILES, {}, 0),
        ):
            with self.subTest(name):
                found = self.finish(self.start([tree], features))
                clean = build(MemorySource(CORE, tree), selection(features))
                self.assertEqual(found["digests"], [clean.digest])
                self.assertEqual((found["counts"]["extracted"], found["counts"]["relinked"]), (extracted, 1))

    def test_stale_keys_are_the_same(self):
        changed = FILES | {"src/part.rs": FILES["src/part.rs"].replace("+ 1", "+ 2")}
        old, new = MemorySource(CORE, FILES), MemorySource(CORE, changed)
        self.build()
        cache = self.cache()
        warm = refresh(build(old, cache=cache), new, cache)
        clean = compare(build(old), build(new))
        self.assertEqual(stale_keys(warm.changes), stale_keys(clean))
        self.assertTrue(stale_keys(clean))
        self.assertEqual(warm.extracted, ("src/part.rs",))

    def test_a_branch_that_was_rewound(self):
        """The cache knows no branch. An old commit is found again and is still not the head."""
        changed = FILES | {"docs/a.md": "# Other\n"}
        old, new = MemorySource(CORE, FILES), MemorySource(CORE, changed)
        refs, cache = RefTracker(), self.cache()
        for source, before in ((old, set()), (new, {old.commit}), (old, set())):
            event = refs.observe(CORE, "main", source.commit, before)
            index = build(source, cache=cache)
            self.assertEqual(index.document["repository"]["commit"], source.commit)
        self.assertEqual(event, "force-pushed")
        self.assertFalse(refs.is_current(CORE, "main", new.commit))
        self.assertEqual(len(cache.extracted), 7)

    def test_file_that_does_not_parse(self):
        broken = FILES | {"src/part.rs": "fn ( {{{ \x01"}
        self.assertEqual(self.build(broken)["extracted"], 6)
        self.assertEqual(self.build(broken)["extracted"], 0)

    def test_failure_of_this_process_is_not_kept(self):
        with patch.object(module.facts.rust, "extract", side_effect=RecursionError):
            build(MemorySource(CORE, FILES), cache=self.cache())
        self.assertEqual(self.build()["extracted"], 4)

    def test_ten_files_changed_among_a_thousand(self):
        before, after = many(1000), many(1000, changed=True)
        self.assertEqual(self.build(before)["extracted"], 1002)
        self.assertEqual(self.build(after)["extracted"], 10)


class Identity(CacheTest):
    def test_nothing_is_shared_across_a_boundary(self):
        self.build()
        self.assertEqual(self.build()["hits"], 6)
        self.assertEqual(self.build(repo=OS)["hits"], 0)
        self.assertEqual(self.build(access="other")["hits"], 0)
        with patch.object(module, "code_version", return_value="sha256:" + "0" * 64):
            self.assertEqual(self.build()["hits"], 0)
        # The same bytes under another path can mean something else.
        self.assertEqual(self.build(FILES | {"src/copy.rs": FILES["src/part.rs"]})["extracted"], 1)

    def test_version_covers_the_code(self):
        first = module.code_version()
        self.assertEqual(module.code_version(), first)
        real = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda path: real(path) + b"#" * (path.name == "rust.py")):
            self.assertNotEqual(module.code_version.__wrapped__(), first)
        with patch.object(module.facts, "EXTRACTOR", "repo-index-extract/0"):
            self.assertNotEqual(module.code_version.__wrapped__(), first)

    def test_source_with_other_bytes_is_refused(self):
        class Lying(MemorySource):
            def blob(self, oid):
                return super().blob(oid) + b"\n"

        self.refused("object_mismatch", build, Lying(CORE, FILES), None, self.cache())
        self.assertEqual(self.build()["hits"], 0)
        self.refused("object_mismatch", build, Lying(CORE, FILES), None, self.cache())
        self.assertEqual(self.build()["hits"], 6)


class Permission(CacheTest):
    def test_only_allowed_files_are_stored(self):
        def but_one(repository, entry):
            return entry.path != "src/secret.rs"

        counts = self.build(allowed=but_one)
        self.assertEqual((counts["stored"], counts["not_allowed"]), (5, 1))
        self.assertEqual(self.build()["extracted"], 1)
        self.assertEqual(self.build(allowed=but_one)["extracted"], 1)  # Stored by another, not read.

    def test_right_that_ends_during_the_build(self):
        answers = iter([True] * 6 + [False] * 6)
        self.assertEqual(self.build(allowed=lambda repository, entry: next(answers))["stored"], 0)

    def test_withdrawn_file_leaves_nothing_behind(self):
        source = MemorySource(CORE, FILES)
        [secret] = [entry.oid for entry in source.entries if entry.path == "src/secret.rs"]
        reading = self.cache()
        for access in ("team", "other"):
            self.build(access=access)
        # A process that read the file before the withdrawal must not bring it back.
        with patch.object(reading, "_load", return_value=(None, True)):
            for entry in source.entries:
                reading.get(source, entry)
        digest = build(source).digest
        self.assertEqual(self.cache().withdraw(CORE, [secret]), 2)
        reading.flush()
        self.assertEqual(reading.stats.stored, 5)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM facts_1 WHERE oid = ?", (secret,)).fetchone(), (0,))
        db.close()
        cache = self.cache()
        self.assertEqual(build(source, cache=cache).digest, digest)
        self.assertEqual((cache.stats.extracted, cache.stats.stored), (1, 0))
        cache.reinstate(CORE, [secret])
        self.assertEqual(self.build()["stored"], 1)

    def test_pending_fact_is_not_reused_after_another_connection_withdraws(self):
        source = MemorySource(CORE, FILES)
        entry = source.entries[0]
        reader = self.cache()
        expected = reader.get(source, entry)
        key = reader._key(CORE, entry)
        self.assertIn(key, reader._pending)
        self.assertEqual(self.cache().withdraw(CORE, [entry.oid]), 0)
        self.assertEqual(reader.get(source, entry), expected)
        self.assertEqual((reader.stats.hits, reader._pending_bytes), (0, 0))
        self.assertNotIn(key, reader._pending)
        reader.flush()
        self.assertEqual(self.cache().size()["rows"], 0)
        self.assertEqual((reader.stats.hits, reader.stats.extracted, reader.stats.stored), (0, 2, 0))

    def test_withdrawn_bytes_are_overwritten(self):
        body = b"canary-" + os.urandom(3000)
        cache = self.cache()
        with patch.object(module.zlib, "compress", return_value=body):
            build(MemorySource(CORE, {"a.md": "# A\n"}), cache=cache)
        self.assertIn(body[:500], self.path.read_bytes())
        cache.withdraw(CORE)
        self.assertNotIn(body[:20], self.path.read_bytes())

    def test_withdrawn_repository(self):
        self.build()
        self.build(repo=OS)
        cache = self.cache()
        self.assertEqual(cache.withdraw(CORE), 6)
        self.assertEqual((self.build()["stored"], self.build()["hits"], self.build(repo=OS)["hits"]), (0, 0, 6))
        cache.reinstate(CORE)
        self.assertEqual(self.build()["stored"], 6)

    def test_withdrawal_that_fails_is_an_error(self):
        cache = self.cache()
        other = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        cache._db.execute("PRAGMA busy_timeout = 1")
        self.refused("storage_unavailable", cache.withdraw, CORE)
        cache.close()
        self.refused("storage_unavailable", cache.withdraw, CORE)

    def test_counts_name_no_file(self):
        counts = self.build(allowed=lambda repository, entry: entry.path != "src/secret.rs")
        self.assertTrue(all(type(value) in (int, bool) for value in counts.values()))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)


class Damage(CacheTest):
    def change(self, statement, *values):
        with sqlite3.connect(self.path) as db:
            db.execute(statement, values)
        db.close()

    def test_altered_and_swapped_rows(self):
        self.build()
        for name, statement in (
            ("body", "UPDATE facts_1 SET body = X'00'"),
            ("digest", "UPDATE facts_1 SET digest = 'sha256:'"),
            ("key", "UPDATE facts_1 SET key = (SELECT MAX(key) FROM facts_1) || used "
                    "WHERE key = (SELECT MIN(key) FROM facts_1)"),
        ):
            with self.subTest(name):
                self.change(statement)
                counts = self.build()
                self.assertEqual(counts["extracted"], 1 if name == "key" else 6)
                self.assertEqual(counts["damaged"], 0 if name == "key" else 6)
                self.assertEqual(self.build()["extracted"], 0)

    def test_well_digested_but_unreadable_fact_is_recomputed(self):
        self.build()
        with sqlite3.connect(self.path) as db:
            key, = db.execute("SELECT key FROM facts_1 ORDER BY key LIMIT 1").fetchone()
        for body in (b"truncated", zlib.compress(b"not JSON"), zlib.compress(b"[]"),
                     zlib.compress(b"x" * 4097), zlib.compress(b"{}") + b"tail"):
            with self.subTest(length=len(body)), patch.object(module, "_MAX_FACT_BYTES", 4096):
                self.change("UPDATE facts_1 SET body = ?, digest = ? WHERE key = ?",
                            body, PersistentCache._digest(key, body), key)
                counts = self.build()
                self.assertEqual((counts["damaged"], counts["hits"], counts["extracted"]), (1, 5, 1))
                self.assertEqual(self.build()["extracted"], 0)

    def test_two_rows_that_changed_places(self):
        self.build()
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT key, body, digest FROM facts_1 ORDER BY key LIMIT 2").fetchall()
            for (key, _, _), (_, body, digest) in zip(rows, reversed(rows), strict=True):
                db.execute("UPDATE facts_1 SET body = ?, digest = ? WHERE key = ?", (body, digest, key))
        db.close()
        self.assertEqual(self.build()["damaged"], 2)

    def test_damaged_pages(self):
        self.build(many(100))
        whole = self.path.read_bytes()
        for name, body in (
            ("zeros", whole[:4096] + bytes(len(whole) - 4096)), ("cut", whole[: len(whole) // 2]),
            ("noise", whole[:200] + os.urandom(len(whole) - 200)),
        ):
            with self.subTest(name):
                self.path.write_bytes(body)
                counts = self.build(many(100))
                self.assertTrue(counts["unavailable"] or counts["extracted"])
                clear(self.path)
                self.assertEqual(self.build(many(100))["stored"], 102)

    def test_damage_that_sqlite_reports_in_bytes_that_are_no_text(self):
        self.build(many(20))
        whole = self.path.read_bytes()
        for seed in (19, 127, 232):  # Each made the message of an error undecodable.
            with self.subTest(seed):
                self.path.write_bytes(whole[:200] + Random(seed).randbytes(len(whole) - 200))
                self.assertTrue(self.build(many(20))["unavailable"])
        clear(self.path)
        cache = self.cache()
        cache._db.close()
        broken = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "")
        cache._db = MagicMock(in_transaction=False, **{"execute.side_effect": broken})
        self.refused("storage_unavailable", cache.size)
        cache._used.add("key")
        cache.flush()
        self.assertTrue(cache.counts()["unavailable"])

    def test_a_body_that_is_no_longer_bytes(self):
        self.build()
        with sqlite3.connect(self.path) as db:
            columns = "key TEXT PRIMARY KEY, repository, oid, body, digest, used"
            db.executescript(f"ALTER TABLE facts_1 RENAME TO old; CREATE TABLE facts_1 ({columns});"
                             "INSERT INTO facts_1 SELECT * FROM old; DROP TABLE old;"
                             "UPDATE facts_1 SET body = CASE used % 2 WHEN 0 THEN 'text' ELSE 7 END;")
        db.close()
        self.assertEqual(self.build()["damaged"], 6)

    def test_a_withdrawal_from_a_damaged_file_is_never_called_done(self):
        """The index no longer knows a row, so a deletion that looks it up there misses it."""
        self.build()
        entry = MemorySource(CORE, FILES).entries[0]
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA writable_schema = ON")
            kept = db.execute("SELECT name, sql, rootpage FROM sqlite_schema WHERE name = 'facts_1_source'").fetchone()
            db.execute("DELETE FROM sqlite_schema WHERE name = 'facts_1_source'")
        db.close()
        with sqlite3.connect(self.path) as db:  # Written while the index is out of sight.
            db.execute("UPDATE facts_1 SET oid = 'moved' WHERE oid = ?", (entry.oid,))
            db.execute("PRAGMA writable_schema = ON")
            db.execute("INSERT INTO sqlite_schema VALUES ('index', ?, 'facts_1', ?, ?)", (kept[0], kept[2], kept[1]))
        db.close()
        self.refused("storage_unavailable", self.cache().withdraw, CORE, ["moved"])
        clear(self.path)

    def test_other_layout_is_left_alone(self):
        self.build()
        self.change("DROP TABLE facts_1")
        self.change("CREATE TABLE facts_1 (other TEXT)")
        self.assertTrue(self.build()["unavailable"])

    def test_file_of_somebody_else(self):
        self.path.write_text("my notes")
        self.refused("not_a_cache", self.cache)
        self.refused("not_a_cache", clear, self.path)
        self.assertEqual(self.path.read_text(), "my notes")
        self.path.unlink()
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE theirs (x)")
        db.close()
        self.refused("not_a_cache", self.cache)
        link = self.path.with_name("link")
        link.symlink_to(self.path)
        self.refused("not_a_cache", PersistentCache, link, access="a", allowed=everyone)
        self.refused("cache_unreadable", PersistentCache, self.path.parent, access="a", allowed=everyone)

    def begin(self):
        """The first step of making a file: a database that holds nothing and names no program."""
        db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(db.close)
        db.execute("PRAGMA auto_vacuum = FULL")
        self.assertEqual(self.path.read_bytes()[68:72], bytes(4))
        return db

    def test_two_processes_that_make_the_file_together(self):
        first = self.begin()
        other = self.cache()
        PersistentCache._open(self.cache(), first)
        index = build(MemorySource(CORE, FILES), None, other)
        other.flush()
        self.assertFalse(other.counts()["unavailable"])
        self.assertEqual(self.build()["extracted"], 0)
        self.assertEqual(index.digest, build(MemorySource(CORE, FILES)).digest)

    def test_a_file_left_unfinished(self):
        def interrupted():
            """Killed while the first page was written. SQLite still has to take it back."""
            self.begin().close()
            journal = bytes.fromhex("d9d505f920a163d7") + bytes(12) + (512).to_bytes(4, "big")
            journal += (4096).to_bytes(4, "big")
            self.path.with_name("facts.db-journal").write_bytes(journal.ljust(512, b"\0"))

        for name, leave in (("begun", lambda: self.begin().close()), ("interrupted", interrupted)):
            with self.subTest(name):
                leave()
                clear(self.path)
                self.assertEqual(list(self.path.parent.iterdir()), [])
                leave()
                self.assertEqual(self.build()["stored"], 6)
                self.assertEqual(self.build()["extracted"], 0)
                with sqlite3.connect(self.path) as db:
                    self.assertEqual(db.execute("PRAGMA auto_vacuum").fetchone(), (1,))
                db.close()
                clear(self.path)

    def test_an_unnamed_database_that_says_anything_is_not_ours(self):
        for statement in ("CREATE TABLE theirs (x)", "PRAGMA user_version = 3", "PRAGMA journal_mode = WAL"):
            with self.subTest(statement):
                self.begin().execute(statement)
                before = self.path.read_bytes()
                self.refused("not_a_cache", self.cache)
                self.refused("not_a_cache", clear, self.path)
                self.assertEqual(self.path.read_bytes(), before)
                self.doCleanups()
                self.setUp()

    def test_a_file_that_is_taken_after_the_first_look(self):
        self.begin().execute("CREATE TABLE theirs (x)")
        with patch.object(module, "_ours", return_value=True):
            self.refused("not_a_cache", self.cache)
        self.assertEqual(self.path.read_bytes()[68:72], bytes(4))

    def test_settings(self):
        for options in ({"access": ""}, {"access": "x" * 201}, {"max_bytes": MIN_BYTES - 1}):
            self.refused("invalid_cache_setting", self.cache, **options)


class Bounds(CacheTest):
    @staticmethod
    def tree(word, count):
        return {name.replace("part", word): text for name, text in many(count).items()}

    def test_the_file_never_outgrows_its_limit(self):
        evicted = 0
        for word in ("one", "two", "three"):
            counts = self.build(self.tree(word, 700), max_bytes=MIN_BYTES)
            evicted += counts["evicted"]
            self.assertEqual((counts["unavailable"], counts["not_stored"]), (False, 0))
            self.assertLessEqual(self.path.stat().st_size, MIN_BYTES)
        self.assertGreater(evicted, 0)

    def test_the_oldest_goes_first(self):
        for word, hits in (("one", 0), ("two", 0), ("one", 242), ("three", 0), ("one", 242)):
            # Two files are the same in every tree and are always found.
            self.assertGreaterEqual(self.build(self.tree(word, 240), max_bytes=MIN_BYTES)["hits"], hits)
        self.assertLess(self.build(self.tree("two", 240), max_bytes=MIN_BYTES)["hits"], 242)

    def test_a_full_file_costs_one_batch_and_not_the_cache(self):
        self.build()
        cache = self.cache()
        [pages] = cache._db.execute("PRAGMA page_count").fetchone()
        cache._db.execute(f"PRAGMA max_page_count = {pages}")
        source = MemorySource(CORE, many(100))
        self.assertEqual(build(source, cache=cache).digest, build(source).digest)
        self.assertEqual((cache.stats.not_stored, cache.stats.stored, cache.stats.unavailable), (102, 0, False))
        self.assertEqual(self.build()["hits"], 6)


class Processes(CacheTest):
    def test_several_at_once(self):
        trees = [many(200), many(200, changed=True)] * 3
        wanted = [build(MemorySource(CORE, tree)).digest for tree in trees[:2]] * 3
        for child in [self.start(trees) for _ in range(4)]:
            found = self.finish(child)
            self.assertEqual(found["digests"], wanted)
            self.assertFalse(found["counts"]["unavailable"])
        self.assertEqual(self.build(many(200))["extracted"], 0)

    def test_killed_while_writing(self):
        """At any moment the file holds whole batches only, and the next process can go on."""
        tree, killed = many(3000), 0
        for wait in (0.3, 0.5, 0.7, 0.9):
            child = self.start([tree])
            limit = time.monotonic() + 30
            while not self.path.exists() and time.monotonic() < limit:
                time.sleep(0.01)
            time.sleep(wait)
            killed += child.poll() is None
            child.send_signal(signal.SIGKILL)
            child.wait()
            db = sqlite3.connect(self.path)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            db.close()
        self.assertGreater(killed, 0)
        counts = self.build(tree)
        self.assertEqual((counts["damaged"], counts["unavailable"]), (0, False))
        self.assertEqual(self.build(tree)["extracted"], 0)

    def test_killed_inside_a_transaction(self):
        """The journal is still there. The half-written batch must vanish."""
        self.build()
        child = subprocess.Popen([sys.executable, "-c", (
            "import sqlite3, sys, time\n"
            "db = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
            "db.execute('PRAGMA cache_size = 1'); db.execute('BEGIN IMMEDIATE')\n"
            "db.execute(\"UPDATE facts_1 SET body = X'00'\")\n"
            "db.executemany('INSERT INTO withdrawn_1 VALUES (?, ?)', [(str(n) * 50, 'x') for n in range(5000)])\n"
            "print('ready', flush=True); time.sleep(60)\n"), str(self.path)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.stdout.close)
        self.assertEqual(child.stdout.readline(), "ready\n")
        child.kill()
        child.wait()
        self.assertTrue(self.path.with_name("facts.db-journal").exists())
        counts = self.build()
        self.assertEqual((counts["hits"], counts["damaged"]), (6, 0))


class Commands(CacheTest):
    def test_size_withdraw_clear(self):
        self.build()

        def run(*arguments):
            return subprocess.run([sys.executable, "-m", "repo_index", "cache", *arguments],
                                  env={**os.environ, "PYTHONPATH": str(SRC)}, capture_output=True, text=True)

        path = str(self.path)
        self.assertEqual(json.loads(run("size", path).stdout)["rows"], 6)
        self.assertEqual(json.loads(run("withdraw", path, "--repo", CORE).stdout), {"removed": 6})
        self.assertIn("repository_required", run("withdraw", path).stderr)
        self.assertEqual(run("clear", path).returncode, 0)
        self.assertFalse(self.path.exists())
        self.assertIn("not_a_cache", run("size", path).stderr)
        self.assertFalse(self.path.exists())

    def test_memory_cache_counts_links_too(self):
        cache = FactCache()
        build(MemorySource(CORE, FILES), cache=cache)
        self.assertEqual((cache.linked, len(cache.extracted)), (1, 6))
