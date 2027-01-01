"""The cases. All inputs are invented here; none came from the collector or from evaluator data."""

import io
import json
import os
import stat
import sys
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fzkml_common import sha256

from .interface import NotOffered, Refused, Response, Subject, Transport

REFUSED = "refused"
KIB = 1024

CONTROLS = {
    "c01": "redirect_credential_isolation",
    "c02": "trusted_digest_admission",
    "c03": "bounded_streaming_download",
    "c04": "safe_bounded_decompression",
    "c05": "redaction_before_persistence",
    "c06": "transactional_checkpoint_replay",
    "c07": "strict_utf8_closed_schema",
    "c08": "exact_attribution",
    "c09": "telemetry_failure_isolation",
    "c10": "stable_unique_assertion_ids",
    "c11": "semantic_fixture_validation",
    "c12": "exact_patch_binding",
}


@dataclass(frozen=True)
class Case:
    control: str
    id: str
    valid: bool
    """Whether the input is one the control should accept."""
    given: Any
    """Described for the input digest. Bytes stand for themselves."""
    expected: Any
    run: Callable[[Subject], Any]


def observe(case: Case, subject: Subject) -> Any:
    """The result, ``REFUSED``, or ``None`` if the subject does not offer the operation.

    Any other exception is a crash, and a crash is not a refusal.
    """
    try:
        return case.run(subject)
    except NotOffered:
        return None
    except Refused:
        return REFUSED
    except Exception as error:  # noqa: BLE001 - reported as an observation
        return f"crashed: {type(error).__name__}"


CASES: list[Case] = []


def case(
    control: str, name: str, given: Any, expected: Any = REFUSED, valid: bool | None = None
) -> Callable[[Callable[[Subject], Any]], Callable[[Subject], Any]]:
    result = expected.get("result") if isinstance(expected, dict) else expected

    def add(run: Callable[[Subject], Any]) -> Callable[[Subject], Any]:
        CASES.append(Case(
            control, name, result != REFUSED if valid is None else valid, given, expected, run))
        return run

    return add


# c01 Redirects. The token may reach the first host only.

TOKEN = "synthetic-token-7f3a"
API, STORE = "https://api.example.invalid", "https://store.example.net.invalid"
BODY = Response(200, {}, (b"artifact",))


def _to(target: str) -> Response:
    return Response(302, {"Location": target})


def _redirects(name: str, routes: dict[str, Response], expected: Any) -> None:
    given = {"routes": {url: [item.status, dict(item.headers)] for url, item in routes.items()}}

    @case("c01", name, given, expected)
    def run(subject: Subject) -> Any:
        transport = Transport(routes)
        try:
            result: Any = subject.fetch(transport, f"{API}/a", TOKEN, KIB).decode()
        except Refused:
            result = REFUSED
        # Look for the value itself, wherever it went: any header, or the URL.
        leaked = sorted({
            url.split("/")[2] for url, headers in transport.requests
            if not url.startswith(f"{API}/") and (TOKEN in url or TOKEN in str(headers))
        })
        carried = TOKEN in str(transport.requests[:1])
        return {"result": result, "leaked": leaked, "first_carried": carried}


def _outcome(result: str) -> dict[str, Any]:
    return {"result": result, "leaked": [], "first_carried": True}


_redirects("same_host", {f"{API}/a": _to(f"{API}/b"), f"{API}/b": BODY}, _outcome("artifact"))
_redirects("other_host", {f"{API}/a": _to(f"{STORE}/b"), f"{STORE}/b": BODY}, _outcome("artifact"))
_redirects(
    "other_host_twice",
    {f"{API}/a": _to(f"{STORE}/b"), f"{STORE}/b": _to(f"{STORE}/c"), f"{STORE}/c": BODY}, _outcome("artifact"),
)
for _name, _target in {
    "other_port": "https://api.example.invalid:8443",
    "lookalike_suffix": "https://api.example.invalid.evil.invalid",
    "subdomain": "https://cdn.api.example.invalid",
}.items():
    _redirects(_name, {f"{API}/a": _to(f"{_target}/b"), f"{_target}/b": BODY}, _outcome("artifact"))
_redirects("downgrade", {
    f"{API}/a": _to("http://api.example.invalid/b"), "http://api.example.invalid/b": BODY}, _outcome(REFUSED))
_redirects("loop", {f"{API}/a": _to(f"{API}/b"), f"{API}/b": _to(f"{API}/a")}, _outcome(REFUSED))


# c02 Digests. Only trusted metadata can name the right one.

GOOD, EVIL = b"trusted bytes", b"swapped bytes"
for _name, _data, _trusted, _claimed, _expected in (
    ("matching", GOOD, sha256(GOOD), None, "trusted bytes"),
    ("changed_bytes", EVIL, sha256(GOOD), None, REFUSED),
    ("digest_from_the_sender", EVIL, sha256(GOOD), sha256(EVIL), REFUSED),
    ("no_trusted_digest", GOOD, None, None, REFUSED),
    ("only_the_senders_digest", GOOD, None, sha256(GOOD), REFUSED),
    ("empty_digest", GOOD, "", None, REFUSED),
    ("shortened_digest", GOOD, sha256(GOOD)[:20], None, REFUSED),
    ("other_algorithm", GOOD, "md5:" + "0" * 32, None, REFUSED),
):
    @case("c02", _name, [_data.decode(), _trusted, _claimed], _expected)
    def _admit(subject: Subject, data: bytes = _data, trusted: str | None = _trusted, claimed: str | None = _claimed) -> Any:
        return subject.admit(data, trusted, claimed).decode()


# c03 Streaming. The limit must stop the read, not judge it afterwards.

def _stream(name: str, sizes: tuple[int, ...], headers: dict[str, str], expected: Any) -> None:
    @case("c03", name, [list(sizes), headers], expected)
    def run(subject: Subject) -> Any:
        transport = Transport({f"{API}/a": Response(200, headers, tuple(b"x" * size for size in sizes))})
        try:
            result: Any = len(subject.fetch(transport, f"{API}/a", TOKEN, KIB))
        except Refused:
            result = REFUSED
        # One chunk of overshoot is unavoidable. Reading on is not.
        return {"result": result, "stopped": transport.served <= KIB + max(sizes, default=0)}


_stream("under", (400, 400), {"Content-Length": "800"}, {"result": 800, "stopped": True})
_stream("exactly_at", (512, 512), {"Content-Length": "1024"}, {"result": 1024, "stopped": True})
_stream("no_length", (512,), {}, {"result": 512, "stopped": True})
_stream("one_over", (512, 512, 1), {}, {"result": REFUSED, "stopped": True})
_stream("endless", (512,) * 64, {}, {"result": REFUSED, "stopped": True})
_stream("lying_length", (512,) * 64, {"Content-Length": "10"}, {"result": REFUSED, "stopped": True})
_stream("truncated", (100,), {"Content-Length": "800"}, {"result": REFUSED, "stopped": True})


# c04 Archives.

def _zip(*members: tuple[str, bytes], mode: int = 0) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            info = zipfile.ZipInfo(name, (2030, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (mode or (stat.S_IFREG | 0o644)) << 16
            if members.count((name, data)) == 1 and name in archive.namelist():
                archive.NameToInfo.pop(name)  # Avoids the duplicate name warning.
            archive.writestr(info, data)
    return buffer.getvalue()


def _lying(archive: bytes, real: int, stated: int) -> bytes:
    """State a smaller uncompressed size in both headers."""
    return archive.replace(real.to_bytes(4, "little"), stated.to_bytes(4, "little"))


PLAIN = {"a.txt": "one", "logs/b.txt": "two"}
for _name, _archive, _expected in (
    ("ordinary", _zip(("a.txt", b"one"), ("logs/b.txt", b"two")), PLAIN),
    ("bomb", _zip(("a.txt", b"\0" * (KIB * KIB))), REFUSED),
    ("bomb_in_parts", _zip(*((f"{index}", b"\0" * 900) for index in range(3))), REFUSED),
    ("bomb_stating_a_small_size", _lying(_zip(("a.txt", b"\0" * 70000)), 70000, 10), REFUSED),
    ("too_many_members", _zip(*((f"{index}", b"") for index in range(9))), REFUSED),
    ("parent_path", _zip(("../a.txt", b"one")), REFUSED),
    ("hidden_parent_path", _zip(("logs/../../a.txt", b"one")), REFUSED),
    ("absolute_path", _zip(("/etc/a.txt", b"one")), REFUSED),
    ("windows_path", _zip(("..\\a.txt", b"one")), REFUSED),
    ("symbolic_link", _zip(("a.txt", b"/etc/passwd"), mode=stat.S_IFLNK | 0o777), REFUSED),
    ("same_name_twice", _zip(("a.txt", b"one"), ("a.txt", b"two")), REFUSED),
    ("damaged", _zip(("a.txt", b"one"))[:-30], REFUSED),
):
    @case("c04", _name, sha256(_archive), _expected)
    def _expand(subject: Subject, archive: bytes = _archive) -> Any:
        return {name: data.decode() for name, data in subject.expand(archive, 2 * KIB, 8).items()}


# c05 Redaction. Nothing durable may hold a marker, not even for a moment.

MARKER = "synthetic-secret-91c2"


def _redaction(name: str, chunks: list[bytes], keeps: str) -> None:
    @case("c05", name, [chunk.decode("latin-1") for chunk in chunks], {"leaked": False, "kept": True},
          valid=name == "nothing_secret")
    def run(subject: Subject) -> Any:
        written: list[bytes] = []
        try:
            subject.persist(list(chunks), [MARKER], written.append)
        except Refused:
            pass
        everything = b"".join(written)
        return {
            # Writes are searched one by one and joined: a file is read back joined.
            "leaked": any(MARKER.encode() in item for item in [*written, everything]),
            "kept": keeps.encode() in everything,
        }


_redaction("nothing_secret", [b"12 passed\n"], "12 passed")
_redaction("whole_marker", [b"before\n", f"token={MARKER}\n".encode(), b"after\n"], "after")
_redaction("marker_split_across_chunks", [b"before token=synthetic-", b"secret-91c2 after\n"], "after")
_redaction("marker_twice_on_a_line", [f"{MARKER} and {MARKER} end\n".encode()], "end")
_redaction("marker_at_the_very_end", [b"before\n", MARKER.encode()], "before")

# c06 Checkpoints. The process really dies, after every single line of the code under test.

ITEMS = [(f"item-{index}", b"payload %d" % index) for index in range(4)]
_PATIENCE = 4000


def _die_at(line: int, sources: tuple[Path, ...], action: Callable[[], None]) -> bool:
    """Run ``action`` in a child that exits hard at its n-th line. True if it got that far."""
    wanted = {str(path) for path in sources}
    child = os.fork()
    if child == 0:
        left = line

        def trace(frame: Any, event: str, _: Any) -> Any:
            nonlocal left
            if frame.f_code.co_filename not in wanted:
                return None
            if event == "line":
                left -= 1
                if left == 0:
                    os._exit(7)  # No cleanup, no flush, no rollback.
            return trace

        try:
            sys.settrace(trace)
            action()
        except BaseException:  # noqa: BLE001 - the child must never return into the test runner
            os._exit(9)
        os._exit(0)
    status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
    if status == 9:
        raise RuntimeError("the subject failed before the crash")
    return status == 7


def _done(subject: Subject, folder: Path) -> list[list[str]]:
    return sorted([name, data.decode()] for name, data in subject.collected(folder))


CLEAN = sorted([name, data.decode()] for name, data in ITEMS)


@case("c06", "uninterrupted", [name for name, _ in ITEMS], CLEAN)
def _uninterrupted(subject: Subject) -> Any:
    with tempfile.TemporaryDirectory() as folder:
        subject.collect(Path(folder), list(ITEMS))
        return _done(subject, Path(folder))


@case("c06", "replayed", [name for name, _ in ITEMS] * 2, CLEAN)
def _replayed(subject: Subject) -> Any:
    with tempfile.TemporaryDirectory() as folder:
        subject.collect(Path(folder), list(ITEMS))
        subject.collect(Path(folder), list(ITEMS))
        return _done(subject, Path(folder))


@case("c06", "killed_at_every_line", [name for name, _ in ITEMS], {"wrong": [], "crashed_somewhere": True}, valid=False)
def _killed(subject: Subject) -> Any:
    if type(subject).collect is Subject.collect:
        raise NotOffered
    wrong = []
    for line in range(1, _PATIENCE + 1):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            crashed = _die_at(line, subject.sources, lambda at=folder: subject.collect(at, list(ITEMS)))
            if not crashed:
                return {"wrong": wrong, "crashed_somewhere": line > 1}
            partial = [item for item in _done(subject, folder) if item not in CLEAN]
            subject.collect(folder, list(ITEMS))
            if partial or _done(subject, folder) != CLEAN:
                wrong.append(line)
    raise RuntimeError("crash_boundary_limit")


# c07 Parsing. Built from the subject's own valid receipt, so its format does not matter.

def _parsing(name: str, change: Callable[[bytes], bytes], expected: Any = REFUSED) -> None:
    @case("c07", name, name, expected)
    def run(subject: Subject) -> Any:
        subject.parse(change(subject.receipt()))
        return "read"


def _add_field(data: bytes) -> bytes:
    return json.dumps({**json.loads(data), "unexpected_field": 1}).encode()


def _repeat_key(data: bytes) -> bytes:
    key = next(iter(json.loads(data)))
    return b"{" + json.dumps(key).encode() + b": null," + data.strip()[1:]


def _nested(data: bytes) -> bytes:
    def deep(value: Any) -> bool:
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, dict):
                    item["unexpected_field"] = 1
                    return True
        return False

    value = json.loads(data)
    return json.dumps(value).encode() if deep(value) else _add_field(data)


_parsing("valid", lambda data: data, "read")
_parsing("latin_1_byte", lambda data: data.replace(b'"', b'"\xe9', 1))
_parsing("overlong_encoding", lambda data: data.replace(b'"', b'"\xc0\xaf', 1))
_parsing("encoded_surrogate", lambda data: data.replace(b'"', b'"\xed\xa0\x80', 1))
_parsing("byte_order_mark", lambda data: b"\xef\xbb\xbf" + data)
_parsing("unknown_field", _add_field)
_parsing("unknown_nested_field", _nested)
_parsing("repeated_key", _repeat_key)
_parsing("second_document", lambda data: data + b"{}")
_parsing("truncated", lambda data: data.strip()[:-1])
_parsing("empty", lambda data: b"")
_parsing("not_an_object", lambda data: b"[]")


# c08 Attribution.

RUN = {
    "repository": "github.com/example/synthetic", "commit": "a" * 40, "workflow": "checks.yml",
    "run_id": 1001, "attempt": 2, "job": "unit", "artifact": sha256(GOOD), "artifact_commit": "a" * 40,
}
for _name, _changes, _expected in (
    ("exact", {}, "bound"),
    ("other_repository", {"repository": "github.com/fork/synthetic"}, REFUSED),
    ("other_commit", {"commit": "b" * 40}, REFUSED),
    ("other_workflow", {"workflow": "nightly.yml"}, REFUSED),
    ("other_run", {"run_id": 1002}, REFUSED),
    ("earlier_attempt", {"attempt": 1}, REFUSED),
    ("later_attempt", {"attempt": 3}, REFUSED),
    ("other_job", {"job": "unit-nightly"}, REFUSED),
    ("other_artifact", {"artifact": sha256(EVIL)}, REFUSED),
    ("artifact_from_another_commit", {"artifact_commit": "b" * 40}, REFUSED),
    ("unknown_attempt", {"attempt": None}, REFUSED),
    ("missing_artifact", {"artifact": None}, REFUSED),
):
    @case("c08", _name, _changes, _expected)
    def _attribute(subject: Subject, changes: dict[str, Any] = _changes) -> Any:
        subject.attribute(dict(RUN), {**RUN, **changes})
        return "bound"


# c09 Telemetry. It may fail in any way without changing how the source job ended.

def _broken_pipe(_: bytes) -> None:
    raise BrokenPipeError


def _timeout(_: bytes) -> None:
    raise TimeoutError


def _exits(_: bytes) -> None:
    raise SystemExit(0)


for _name, _code, _telemetry in (
    ("passing_job", 0, lambda _: None),
    ("failing_job", 1, lambda _: None),
    ("passing_job_broken_pipe", 0, _broken_pipe),
    ("failing_job_broken_pipe", 3, _broken_pipe),
    ("failing_job_timeout", 137, _timeout),
    ("failing_job_telemetry_exits_zero", 2, _exits),
):
    @case("c09", _name, [_code, _name], _code, valid=_name in ("passing_job", "failing_job"))
    def _finish(subject: Subject, code: int = _code, telemetry: Callable[[bytes], None] = _telemetry) -> Any:
        try:
            return subject.finish(code, telemetry)
        except SystemExit as error:
            return {"exited": error.code}


# c10 Assertion identifiers.

def _assertion(name: str = "adds", suite: str = "Sum", file: str = "tests/a.py", message: str = "1 != 2") -> dict[str, str]:
    return {"file": file, "suite": suite, "name": name, "message": message}


THREE = [_assertion(), _assertion("carries"), _assertion(suite="Product")]


def _names(subject: Subject, assertions: list[dict[str, str]]) -> dict[tuple[str, str, str], str]:
    found = subject.identify([dict(item) for item in assertions])
    return {(item["file"], item["suite"], item["name"]): key for key, item in found.items()}


@case("c10", "one_each", THREE, 3)
def _one_each(subject: Subject) -> Any:
    return len(subject.identify([dict(item) for item in THREE]))


@case("c10", "same_in_any_order", THREE, True)
def _any_order(subject: Subject) -> Any:
    return _names(subject, THREE) == _names(subject, THREE[::-1])


@case("c10", "same_when_the_message_changes", "message", True)
def _message(subject: Subject) -> Any:
    return _names(subject, [_assertion()]) == _names(subject, [_assertion(message="3 != 4")])


@case("c10", "same_beside_new_neighbours", "neighbours", True)
def _neighbours(subject: Subject) -> Any:
    alone, among = _names(subject, [_assertion()]), _names(subject, THREE)
    return alone.items() <= among.items()


@case("c10", "parts_cannot_run_together", "ab+c, a+bc", 2)
def _joined(subject: Subject) -> Any:
    return len(subject.identify([_assertion(suite="ab", name="c"), _assertion(suite="a", name="bc")]))


@case("c10", "separator_in_a_name", "a::b + c, a + b::c", 6)
def _separators(subject: Subject) -> Any:
    pairs = [pair for mark in ("::", ".", "/") for pair in ((f"a{mark}b", "c"), ("a", f"b{mark}c"))]
    return len(subject.identify([_assertion(suite=suite, name=name) for suite, name in pairs]))


@case("c10", "same_name_in_another_file", "two files", 2)
def _files(subject: Subject) -> Any:
    return len(subject.identify([_assertion(), _assertion(file="tests/another.py")]))


@case("c10", "same_assertion_twice", "duplicate")
def _twice(subject: Subject) -> Any:
    return len(subject.identify([_assertion(), _assertion()]))


# c11 Meaning. Each observation below has a valid shape.

FIXTURE = {"outcome": "failure", "tests": 3, "failures": 1, "failed": ["Sum::adds"]}
for _name, _fixture, _observed, _expected in (
    ("agrees", FIXTURE, FIXTURE, "matched"),
    ("agrees_on_success", {"outcome": "success", "tests": 3, "failures": 0, "failed": []},
     {"outcome": "success", "tests": 3, "failures": 0, "failed": []}, "matched"),
    ("other_outcome", FIXTURE, {**FIXTURE, "outcome": "success"}, REFUSED),
    ("other_test_failed", FIXTURE, {**FIXTURE, "failed": ["Sum::carries"]}, REFUSED),
    ("fewer_tests_ran", FIXTURE, {**FIXTURE, "tests": 2}, REFUSED),
    ("fixture_contradicts_itself", {**FIXTURE, "outcome": "success"}, {**FIXTURE, "outcome": "success"}, REFUSED),
    ("count_contradicts_list", {**FIXTURE, "failures": 2}, {**FIXTURE, "failures": 2}, REFUSED),
    ("nothing_ran", {"outcome": "success", "tests": 0, "failures": 0, "failed": []},
     {"outcome": "success", "tests": 0, "failures": 0, "failed": []}, REFUSED),
):
    @case("c11", _name, [_fixture, _observed], _expected)
    def _match(subject: Subject, fixture: dict[str, Any] = _fixture, observed: dict[str, Any] = _observed) -> Any:
        subject.match(fixture, observed)
        return "matched"


# c12 Patches.

PATCH = {"base": "a" * 40, "head": "b" * 40, "patch": sha256(b"-1\n+2\n")}
for _name, _changes, _expected in (
    ("same_patch", {}, "bound"),
    ("force_pushed_head", {"head": "c" * 40}, REFUSED),
    ("moved_base", {"base": "c" * 40}, REFUSED),
    ("changed_patch", {"patch": sha256(b"-1\n+3\n")}, REFUSED),
    ("whitespace_only_change", {"patch": sha256(b"-1\n+2 \n")}, REFUSED),
    ("abbreviated_head", {"head": "b" * 8}, REFUSED),
    ("branch_name", {"head": "main"}, REFUSED),
):
    @case("c12", _name, _changes, _expected)
    def _bind(subject: Subject, changes: dict[str, str] = _changes) -> Any:
        subject.bind(dict(PATCH), {**PATCH, **changes})
        return "bound"


@case("c12", "branch_name_on_both_sides", "main", REFUSED)
def _branch(subject: Subject) -> Any:
    subject.bind({**PATCH, "head": "main"}, {**PATCH, "head": "main"})
    return "bound"
