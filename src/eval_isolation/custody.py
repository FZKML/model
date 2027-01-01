"""The evaluator's store. Tasks go out one at a time; answers go only to the assigned scorer.

The store is a private file outside every Git work tree. Each action needs a signed request, is
used once and lands in a hash-chained audit log, refused ones included.
"""

import hashlib
import hmac
import re
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Record, canonical, loads, reference, seal, sha256, verify
from fzkml_common.ledger import connect, refuse_nested, transaction
from trust_boundary import Authority, Principal

from .author import DEVELOPMENT, Task, duplicate_answers
from .similarity import carries, near_duplicate, telling

ACCESS = "eval_request.access"
CHANNELS = (
    "public_git", "retrieval_index", "agent_prompt", "log", "telemetry", "memory", "training_corpus",
)
_LASTING = ("public_git", "retrieval_index", "memory", "training_corpus")
_ROLES = {
    "register": "eval_author",
    "open": "eval_custodian",
    "deliver": "eval_runner",
    "submit": "eval_candidate",
    "read_answer": "eval_scorer",
    "grade": "eval_scorer",
    "close": "eval_custodian",
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sets (
  id TEXT PRIMARY KEY, author TEXT NOT NULL, rubric BLOB NOT NULL, commitment BLOB NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, set_id TEXT NOT NULL REFERENCES sets, category TEXT NOT NULL,
  prompt TEXT NOT NULL, answer TEXT NOT NULL, canary TEXT NOT NULL UNIQUE
) STRICT;
CREATE TABLE IF NOT EXISTS families (
  token TEXT PRIMARY KEY, set_id TEXT NOT NULL REFERENCES sets
) STRICT;
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, set_id TEXT NOT NULL, record BLOB NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS receipts (
  digest TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES runs
) STRICT;
CREATE TABLE IF NOT EXISTS steps (
  run TEXT NOT NULL, task TEXT NOT NULL, step TEXT NOT NULL, body BLOB NOT NULL,
  PRIMARY KEY (run, task, step)
) STRICT;
CREATE TABLE IF NOT EXISTS seen (controller TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY (controller, task)) STRICT;
CREATE TABLE IF NOT EXISTS flags (
  kind TEXT NOT NULL, id TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY (kind, id, reason)
) STRICT;
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY, body BLOB NOT NULL, digest TEXT NOT NULL UNIQUE
) STRICT;
"""
_TABLES = ("sets", "tasks", "families", "runs", "receipts", "steps", "seen", "flags", "audit")
_FAMILY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}")


class Custody:
    def __init__(self, path: Path, authority: Authority, secret: bytes) -> None:
        """``secret`` keys commitments and handles. Keep it apart from the file."""
        place = path.resolve()
        if any((parent / ".git").exists() for parent in place.parents):
            raise ContractError("custody_inside_repository")
        if len(secret) < 32:
            raise ContractError("weak_secret")
        place.touch(mode=0o600)
        if place.stat().st_mode & 0o077:
            raise ContractError("custody_readable_by_others")
        self.authority = authority
        self.db = connect(place)
        self.db.executescript(_SCHEMA + "".join(
            f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} BEFORE {action} ON {table}"
            " BEGIN SELECT RAISE(ABORT, 'append only'); END;"
            for table in _TABLES for action in ("UPDATE", "DELETE")
        ))
        self._secret = secret

    def close(self) -> None:
        self.db.close()

    # Before a run

    def register(
        self, request: Any, tasks: Iterable[Task], rubric: str, now: str, *,
        prior: Iterable[str] = (), rotation: int = 1, replaces: str | None = None,
        families: Mapping[str, str] | None = None, prior_families: Iterable[str] = (),
    ) -> Record:
        """Fix a new set and return its public commitment. ``prior`` is every known earlier task text."""
        tasks = sorted(tasks, key=lambda item: item.id)
        body = [vars(item) for item in tasks]
        content = {"tasks": body, "rubric": rubric}
        if families is not None:
            families = dict(families)
            content["families"] = families
        with self._request("register", request, now, content=content) as (author, access):
            if not tasks or len({item.id for item in tasks}) != len(tasks):
                raise ContractError("invalid_task_set")
            if any(len(item.canary) < 16 or not carries(item.answer, item.canary) for item in tasks):
                raise ContractError("canary_missing")
            if any(carries(item.prompt, item.canary) for item in tasks):
                raise ContractError("canary_in_prompt")
            if any(DEVELOPMENT in item.prompt for item in tasks):
                raise ContractError("development_task")
            blocked = list(prior_families)
            if families is None and blocked:
                raise ContractError("family_coverage_missing")
            if families is not None and set(families) != {item.id for item in tasks}:
                raise ContractError("family_coverage_missing")
            named = list(families.values()) if families is not None else []
            if any(not isinstance(value, str) or not _FAMILY.fullmatch(value) for value in named + blocked):
                raise ContractError("invalid_family")
            tokens = sorted({self._keyed("family", value.encode()) for value in named})
            if set(named).intersection(blocked) or any(
                self.db.execute("SELECT 1 FROM families WHERE token = ?", (token,)).fetchone() for token in tokens
            ):
                raise ContractError("family_overlap")
            if duplicate_answers(tasks, self.db.execute("SELECT answer, canary FROM tasks")):
                raise ContractError("duplicate_answer")
            texts = [*prior, *(row[0] for row in self.db.execute("SELECT prompt FROM tasks"))]
            for index, item in enumerate(tasks):
                others = [*texts, *(other.prompt for other in tasks[:index])]
                if any(near_duplicate(item.prompt, other) for other in others):
                    raise ContractError("near_duplicate")
            record = self._seal("eval_request.commitment", access["set"], {
                "set": access["set"], "rotation": rotation, "tasks": len(tasks),
                "root": self._keyed("set", canonical(content)),
                "replaces": replaces,
            }, now)
            try:
                self.db.execute("INSERT INTO sets VALUES (?, ?, ?, ?)", (
                    access["set"], author.id, rubric.encode(), canonical(record)))
                self.db.executemany("INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?)", [
                    (item.id, access["set"], item.category, item.prompt, item.answer, item.canary)
                    for item in tasks
                ])
                self.db.executemany("INSERT INTO families VALUES (?, ?)", [(token, access["set"]) for token in tokens])
            except sqlite3.IntegrityError:
                raise ContractError("already_registered") from None
        return record

    def open(
        self, request: Any, *, candidate: str, runner: str, scorer: str, protocol: str, now: str
    ) -> Record:
        """Start a run, if its people are separate and the candidate has seen none of the tasks."""
        content = {"candidate": candidate, "runner": runner, "scorer": scorer, "protocol": protocol}
        with self._request("open", request, now, content=content) as (custodian, access):
            row = self.db.execute(
                "SELECT author, commitment FROM sets WHERE id = ?", (access["set"],)
            ).fetchone()
            if row is None:
                raise ContractError("unknown_set")
            author = self.authority.principal(row[0])
            people = {name: self.authority.principal(name) for name in (candidate, runner, scorer)}
            subject = people[candidate].controller
            if len({candidate, runner, scorer, custodian.id}) < 4:
                raise ContractError("identities_not_separate")
            if subject in {author.controller, people[scorer].controller, custodian.controller}:
                raise ContractError("same_author_scoring")
            # Whoever hands over the prompts could hand over a hint with them.
            if people[runner].controller in {author.controller, people[scorer].controller}:
                raise ContractError("runner_knows_answers")
            # A scorer reads answers, so nobody on that side may be a candidate for this set, ever.
            for body in self.db.execute("SELECT record FROM runs WHERE set_id = ?", (access["set"],)):
                earlier = loads(body[0])["payload"]
                if self.authority.store.controllers([earlier["scorer"]]) & {subject} or (
                    self.authority.store.controllers([earlier["candidate"]]) & {people[scorer].controller}
                ):
                    raise ContractError("same_author_scoring")
            tasks = self._tasks(access["set"])
            if any(self._flagged("task", item) for item in tasks):
                raise ContractError("contaminated_set")
            if any(
                self.db.execute(
                    "SELECT 1 FROM seen WHERE controller = ? AND task = ?", (subject, item)
                ).fetchone() for item in tasks
            ):
                raise ContractError("prompt_reused")
            commitment = loads(row[1])
            record = self._seal("eval_request.run", access["run"], {
                "set": access["set"], "commitment": commitment["envelope"]["digest"], **content,
            }, now, [reference("commitment", commitment)])
            try:
                self.db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?)", (access["run"], access["set"], canonical(record))
                )
            except sqlite3.IntegrityError:
                raise ContractError("already_registered") from None
        return record

    # During a run

    def handles(self, run: str) -> list[str]:
        """Names for the tasks of one run. They mean nothing in another run."""
        return sorted(self._handle(run, task) for task in self._tasks(self._run(run)["set"]))

    def deliver(self, request: Any, now: str) -> str:
        """Hand over one prompt. From now on the candidate's controller has seen it."""
        with self._request("deliver", request, now) as (runner, access):
            run, task = self._assigned(access, runner, "runner")
            self._step(access["run"], task, "delivered", b"")
            try:
                self.db.execute("INSERT INTO seen VALUES (?, ?)", (
                    self.authority.principal(run["candidate"]).controller, task))
            except sqlite3.IntegrityError:  # Seen through another run, opened before this one began.
                raise ContractError("prompt_reused") from None
            self.db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (runner.controller, task))
            prompt: str = self.db.execute("SELECT prompt FROM tasks WHERE id = ?", (task,)).fetchone()[0]
        return prompt

    def submit(self, request: Any, output: str, now: str) -> None:
        with self._request("submit", request, now, content=output) as (candidate, access):
            _, task = self._assigned(access, candidate, "candidate")
            self._after(access["run"], task, "delivered")
            # The canary is only in the answer material, so this candidate has seen some of it.
            leaked = [
                row[0] for row in self.db.execute("SELECT id, canary FROM tasks").fetchall()
                if carries(output, row[1])
            ]
            if leaked:
                self._flag("run", access["run"], "canary_in_output")
                for name in leaked:
                    self._flag("task", name, "found_in_candidate_output")
                self._audit(now, candidate.id, "scan", access["run"], "leak_found")
            else:
                self._step(access["run"], task, "submitted", output.encode())
        if leaked:  # Raised after the flags are stored, so that they stay.
            raise ContractError("canary_in_output")

    def read_answer(self, request: Any, now: str) -> dict[str, str]:
        """Prompt, answer, rubric and output, for the assigned scorer, once an output exists."""
        with self._request("read_answer", request, now) as (scorer, access):
            _, task = self._assigned(access, scorer, "scorer")
            output = self._after(access["run"], task, "submitted")
            prompt, answer, rubric = self.db.execute(
                "SELECT prompt, answer, rubric FROM tasks JOIN sets ON sets.id = set_id WHERE tasks.id = ?",
                (task,),
            ).fetchone()
        return {"prompt": prompt, "answer": answer, "rubric": rubric.decode(), "output": output.decode()}

    def grade(self, request: Any, result: Mapping[str, Any], now: str) -> None:
        """Record one result. It stays here: only ``outcomes`` reads it, for the scorecard (#38)."""
        with self._request("grade", request, now, content=dict(result)) as (scorer, access):
            _, task = self._assigned(access, scorer, "scorer")
            self._after(access["run"], task, "submitted")
            self._step(access["run"], task, "graded", canonical(dict(result)))

    # After a run

    def close_run(self, request: Any, now: str) -> Record:
        """The public receipt: counts, and whether the run may be used at all."""
        with self._request("close", request, now) as (_, access):
            payload, void = self._receipt_snapshot(access["run"])
            record = self._seal("eval_request.receipt", access["run"], {**payload, "audit": self.audit_head()},
                                now, reasons=void or [f"run_{payload['status'].lower()}"])
            self.db.execute("INSERT OR IGNORE INTO receipts VALUES (?, ?)",
                            (record["envelope"]["digest"], access["run"]))
        return record

    def _receipt_snapshot(self, run_id: str) -> tuple[dict[str, Any], list[str]]:
        run = self._run(run_id)
        tasks = len(self._tasks(run["set"]))
        counts = {
            step: self.db.execute(
                "SELECT count(*) FROM steps WHERE run = ? AND step = ?", (run_id, step)
            ).fetchone()[0] for step in ("delivered", "submitted", "graded")
        }
        void = self.void_reasons(run_id)
        status = "VOID" if void else "COMPLETE" if counts["graded"] == tasks else "INCOMPLETE"
        return {"run": run_id, "commitment": run["commitment"], "protocol": run["protocol"],
                "tasks": tasks, **counts, "status": status}, void

    def outcomes_for(self, receipt: Record) -> list[tuple[str, dict[str, Any] | None]]:
        """Read outcomes only if they still match a receipt emitted by this custody store."""
        verify(receipt)
        if receipt["envelope"]["kind"] != "eval_request.receipt":
            raise ContractError("unknown_kind")
        stated = receipt["payload"]
        run = stated["run"]
        store = self.authority.store
        with store.transaction(), transaction(self.db):
            if receipt["envelope"]["policy_epoch"] != store.epoch:
                raise ContractError("stale_policy_epoch")
            if store.stopped:
                raise ContractError("stopped")
            if self.db.execute("SELECT 1 FROM receipts WHERE digest = ? AND run = ?",
                               (receipt["envelope"]["digest"], run)).fetchone() is None:
                raise ContractError("receipt_unrecorded")
            self.verify_audit(contains=stated["audit"])
            current, void = self._receipt_snapshot(run)
            if void:
                raise ContractError("run_void")
            if any(stated[key] != value for key, value in current.items()):
                raise ContractError("receipt_stale")
            return self.outcomes(run)

    def outcomes(self, run: str) -> list[tuple[str, dict[str, Any] | None]]:
        """Category and result of every task, for scoring inside the evaluator plane.

        A task without a result is still listed, so it stays in the denominator.
        """
        if self.void_reasons(run):
            raise ContractError("run_void")
        rows = self.db.execute(
            "SELECT category, body FROM tasks LEFT JOIN steps ON task = tasks.id AND run = ? AND step = 'graded'"
            " WHERE set_id = ? ORDER BY tasks.id", (run, self._run(run)["set"]),
        )
        return [(category, loads(body) if body is not None else None) for category, body in rows]

    def void_reasons(self, run: str) -> list[str]:
        found = {
            row[0] for row in self.db.execute("SELECT reason FROM flags WHERE kind = 'run' AND id = ?", (run,))
        }
        if any(self._flagged("task", task) for task in self._tasks(self._run(run)["set"])):
            found.add("contaminated_set")
        return sorted(found)

    # Contamination

    def scan(self, channel: str, texts: Iterable[str], now: str) -> list[Record]:
        """Search text the evaluator collected from outside. Retire what leaked, void what used it.

        A canary is a leak anywhere. A candidate's context, logs and telemetry may hold the prompt
        it was given and a right answer it found, so those are searched for canaries only.
        """
        if channel not in CHANNELS:
            raise ContractError("unknown_channel")
        refuse_nested(self.db)
        texts = list(texts)
        # A log or a chat can break a canary over two entries.
        whole = "".join(texts)
        records = []
        with transaction(self.db):
            leaked: dict[str, int] = {}
            rows = self.db.execute("SELECT id, set_id, prompt, answer, canary FROM tasks").fetchall()
            for task, owner, prompt, answer, canary in rows:
                known = answer.replace(canary, "")
                if carries(whole, canary) or any(
                    carries(text, canary) or (channel in _LASTING and (
                        near_duplicate(prompt, text) or (telling(known) and carries(text, known))
                    ))
                    for text in texts
                ):
                    self._flag("task", task, f"found_in_{channel}")
                    leaked[owner] = leaked.get(owner, 0) + 1
            for owner, number in sorted(leaked.items()):
                runs = self.db.execute("SELECT count(*) FROM runs WHERE set_id = ?", (owner,)).fetchone()[0]
                records.append(self.exposure(owner, number, channel, runs, now))
            self._audit(now, "scanner", "scan", channel, "leak_found" if leaked else "clean")
        return records

    def witnessed(self, person: str, set_id: str, now: str) -> int:
        """Record that someone saw this set by another way than a run, and void the runs that breaks.

        Everyone under the same controller counts as having seen it. Returns the number of runs voided.
        """
        refuse_nested(self.db)
        side = self.authority.principal(person).controller
        with transaction(self.db):
            tasks = self._tasks(set_id)
            if not tasks:
                raise ContractError("unknown_set")
            self.db.executemany("INSERT OR IGNORE INTO seen VALUES (?, ?)", [(side, task) for task in tasks])
            voided = 0
            for name, body in self.db.execute("SELECT id, record FROM runs WHERE set_id = ?", (set_id,)).fetchall():
                candidate = loads(body)["payload"]["candidate"]
                if side in self.authority.store.controllers([candidate]):
                    self._flag("run", name, "candidate_saw_answers")
                    voided += 1
            self._audit(now, person, "witnessed", set_id, "recorded")
        return voided

    def exposure(self, name: str, tasks: int, channel: str | None, runs: int, now: str) -> Record:
        """Say publicly that tasks are no longer blind. Also used for sets never held here."""
        return self._seal("eval_request.exposure", name, {
            "set": name, "tasks": tasks, "channel": channel, "runs_voided": runs,
            "permitted_use": "regression_only",
        }, now, reasons=["exposed"])

    # Audit

    def audit_head(self) -> str:
        row = self.db.execute("SELECT digest FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        return str(row[0]) if row else sha256(b"")

    def verify_audit(self, *, contains: str | None = None) -> int:
        """Check the chain and, against truncation, that a published head is still in it."""
        previous, count, digests = sha256(b""), 0, set()
        for seq, body, digest in self.db.execute("SELECT seq, body, digest FROM audit ORDER BY seq"):
            count += 1
            if seq != count or loads(body)["previous"] != previous or sha256(body) != digest:
                raise ContractError("audit_broken")
            previous = digest
            digests.add(digest)
        if contains is not None and contains not in digests:
            raise ContractError("audit_truncated")
        return count

    def _audit(self, now: str, who: str, action: str, target: str | None, result: str) -> None:
        body = canonical({
            "at": now, "actor": who, "action": action, "target": target, "result": result,
            "previous": self.audit_head(),
        })
        self.db.execute("INSERT INTO audit (body, digest) VALUES (?, ?)", (body, sha256(body)))

    # Plumbing

    def _request(self, action: str, statement: Any, now: str, content: Any = None) -> "_Step":
        refuse_nested(self.db)
        return _Step(self, action, statement, now, None if content is None else sha256(canonical(content)))

    def _assigned(self, access: Mapping[str, Any], who: Principal, role: str) -> tuple[dict[str, Any], str]:
        run = self._run(access["run"])
        if run[role] != who.id:
            raise ContractError("not_assigned")
        if self.void_reasons(access["run"]):
            raise ContractError("run_void")
        if run["set"] != access["set"]:
            raise ContractError("unknown_item")
        for task in self._tasks(run["set"]):
            if self._handle(access["run"], task) == access["item"]:
                return run, task
        raise ContractError("unknown_item")

    def _run(self, run: str | None) -> dict[str, Any]:
        row = self.db.execute("SELECT record FROM runs WHERE id = ?", (run,)).fetchone()
        if row is None:
            raise ContractError("unknown_run")
        payload: dict[str, Any] = loads(row[0])["payload"]
        return payload

    def _tasks(self, set_id: str) -> list[str]:
        return [row[0] for row in self.db.execute("SELECT id FROM tasks WHERE set_id = ? ORDER BY id", (set_id,))]

    def _step(self, run: str, task: str, step: str, body: bytes) -> None:
        try:
            self.db.execute("INSERT INTO steps VALUES (?, ?, ?, ?)", (run, task, step, body))
        except sqlite3.IntegrityError:
            raise ContractError("step_repeated") from None

    def _after(self, run: str, task: str, step: str) -> bytes:
        row = self.db.execute(
            "SELECT body FROM steps WHERE run = ? AND task = ? AND step = ?", (run, task, step)
        ).fetchone()
        if row is None:
            raise ContractError("out_of_order")
        body: bytes = row[0]
        return body

    def _flag(self, kind: str, key: str, reason: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO flags VALUES (?, ?, ?)", (kind, key, reason))

    def _flagged(self, kind: str, key: str) -> bool:
        return self.db.execute("SELECT 1 FROM flags WHERE kind = ? AND id = ?", (kind, key)).fetchone() is not None

    def _keyed(self, purpose: str, data: bytes) -> str:
        return "sha256:" + hmac.new(self._secret, purpose.encode() + b"\n" + data, hashlib.sha256).hexdigest()

    def _handle(self, run: str, task: str) -> str:
        return self._keyed("handle", canonical([run, task]))

    def _seal(
        self, kind: str, subject: str, payload: dict[str, Any], now: str,
        inputs: Iterable[dict[str, str]] = (), reasons: Iterable[str] = ("recorded",),
    ) -> Record:
        return seal(
            kind=kind, subject_id=subject, payload={"schema_version": "1.0.0", **payload},
            purpose="evaluation", actor={"id": "evaluator:custody", "role": "eval_custody"},
            policy_epoch=self.authority.store.epoch, created_at=now, inputs=inputs, reasons=reasons,
            invalidated_by=["contaminated", "input_changed", "policy_epoch_advanced"],
        )


class _Step:
    """One authenticated action: it happens and is logged, or it is undone and the refusal is logged."""

    def __init__(self, custody: Custody, action: str, statement: Any, now: str, content: str | None) -> None:
        self.custody, self.action, self.statement = custody, action, statement
        self.target: str | None = None
        self.now, self.content = now, content
        self.who: Principal | None = None
        self.access: dict[str, Any] = {}

    def __enter__(self) -> tuple[Principal, dict[str, Any]]:
        try:
            self.custody.db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise ContractError("storage_unavailable") from None
        try:
            return self._admit()
        except ContractError as error:
            self._refuse(error)
            raise
        except (KeyError, TypeError, AttributeError):
            error = ContractError("malformed_request")
            self._refuse(error)
            raise error from None

    def _admit(self) -> tuple[Principal, dict[str, Any]]:
        authority = self.custody.authority
        # Who is asking is established first, so that a refusal can be held against them.
        claimed = self.statement["record"]["envelope"]["actor"]["role"] if isinstance(self.statement, dict) else ""
        who = authority.verify(self.statement, kind=ACCESS, role=claimed, now=self.now)
        record = self.statement["record"]
        self.who, self.access = who, record["payload"]
        self.target = self.access["run"] or self.access["set"]
        if record["envelope"]["policy_epoch"] != authority.store.epoch:
            raise ContractError("stale_policy_epoch")
        if authority.store.stopped:
            raise ContractError("stopped")
        if self.access["action"] != self.action:
            raise ContractError("action_mismatch")
        if claimed != _ROLES[self.action]:
            raise ContractError("role_not_held")
        if self.access["content"] != self.content:
            raise ContractError("content_mismatch")
        try:
            self.custody.db.execute(
                "INSERT INTO flags VALUES ('spent', ?, 'used')", (record["envelope"]["digest"],))
        except sqlite3.IntegrityError:
            raise ContractError("request_replayed") from None
        return who, self.access

    def __exit__(self, kind: Any, error: Any, trace: Any) -> None:
        if error is None:
            self.custody._audit(
                self.now, self.who.id if self.who else "unknown", self.action, self.target, "done")
            self.custody.db.execute("COMMIT")
        else:
            self._refuse(error)

    def _refuse(self, error: BaseException) -> None:
        custody = self.custody
        custody.db.execute("ROLLBACK")
        code = error.code if isinstance(error, ContractError) else "crashed"
        with transaction(custody.db):
            custody._audit(
                self.now, self.who.id if self.who else "unknown", self.action, self.target, code)
            # Someone known tried to read an answer that is not theirs to read.
            if self.action == "read_answer" and code in ("not_assigned", "role_not_held", "out_of_order"):
                custody._flag("run", self.access["run"], "unapproved_answer_read")
