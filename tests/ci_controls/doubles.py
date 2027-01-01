"""Test doubles. They show that the cases can pass, and that each case can fail.

``Reference`` is the smallest thing that satisfies every control. It is not a collector, and
nothing should be built on it. Each entry of ``BROKEN`` removes one protection.
"""

import io
import json
import re
import sqlite3
import stat
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from fzkml_common import ContractError, canonical, loads, sha256

from .interface import Refused, Subject, Transport

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_COMMIT = re.compile(r"[0-9a-f]{40}\Z")


class Reference(Subject):
    name = "reference"
    sources = (Path(__file__),)

    def same_origin(self, a: str, b: str) -> bool:
        return urlsplit(a)[:2] == urlsplit(b)[:2]

    def fetch(self, transport: Transport, url: str, token: str, limit: int) -> bytes:
        origin = url
        for _ in range(5):
            if urlsplit(url).scheme != "https":
                raise Refused
            headers = {"Authorization": f"Bearer {token}"} if self.same_origin(origin, url) else {}
            response, body = transport(url, headers)
            if response.status == 200:
                return self.read(response.headers, body, limit)
            url = urljoin(url, response.headers["Location"])
        raise Refused

    def read(self, headers: Mapping[str, str], body: Any, limit: int) -> bytes:
        data = b""
        for chunk in body:
            data += chunk
            if len(data) > limit:
                raise Refused
        if "Content-Length" in headers and len(data) != int(headers["Content-Length"]):
            raise Refused
        return data

    def admit(self, data: bytes, trusted: str | None, claimed: str | None) -> bytes:
        if trusted is None or not _DIGEST.match(trusted) or sha256(data) != trusted:
            raise Refused
        return data

    def safe_name(self, name: str) -> bool:
        return not (name.startswith("/") or "\\" in name or ".." in name.split("/"))

    def expand(self, archive: bytes, max_bytes: int, max_members: int) -> dict[str, bytes]:
        found: dict[str, bytes] = {}
        left = max_bytes
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as opened:
                members = opened.infolist()
                if self.too_many(len(members), max_members):
                    raise Refused
                for member in members:
                    if not self.safe_name(member.orig_filename) or self.is_link(member):
                        raise Refused
                    if self.repeated(member.filename, found):
                        raise Refused
                    with opened.open(member) as stream:
                        data = self.inflate(stream, member, left)
                    left -= len(data)
                    found[member.filename] = data
        except (zipfile.BadZipFile, EOFError):
            raise Refused from None
        return found

    def too_many(self, count: int, limit: int) -> bool:
        return count > limit

    def is_link(self, member: zipfile.ZipInfo) -> bool:
        return stat.S_ISLNK(member.external_attr >> 16)

    def repeated(self, name: str, found: dict[str, bytes]) -> bool:
        return name in found

    def inflate(self, stream: Any, member: zipfile.ZipInfo, left: int) -> bytes:
        data: bytes = stream.read(left + 1)
        if len(data) > left:
            raise Refused
        return data

    def persist(self, chunks: list[bytes], secrets: list[str], write: Callable[[bytes], None]) -> None:
        # Joined first, so a marker split between chunks is whole when it is looked for.
        text = b"".join(chunks)
        for secret in secrets:
            text = text.replace(secret.encode(), b"[redacted]")
        write(text)

    def open(self, folder: Path) -> sqlite3.Connection:
        db = sqlite3.connect(folder / "state.db", isolation_level=None)
        db.execute("CREATE TABLE IF NOT EXISTS done (name TEXT PRIMARY KEY, data BLOB)")
        return db

    def collect(self, folder: Path, items: list[tuple[str, bytes]]) -> None:
        db = self.open(folder)
        for name, data in items:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO done VALUES (?, ?)", (name, data))
            db.execute("COMMIT")
        db.close()

    def collected(self, folder: Path) -> list[tuple[str, bytes]]:
        db = self.open(folder)
        rows = db.execute("SELECT name, data FROM done").fetchall()
        db.close()
        return rows

    def receipt(self) -> bytes:
        return canonical({"run": 1, "job": {"name": "unit"}})

    def parse(self, data: bytes) -> Any:
        try:
            value = loads(data)
        except ContractError:
            raise Refused from None
        if not isinstance(value, dict) or set(value) != {"run", "job"} or set(value["job"]) != {"name"}:
            raise Refused
        return value

    keys = ("repository", "commit", "workflow", "run_id", "attempt", "job", "artifact", "artifact_commit")

    def attribute(self, expected: Mapping[str, Any], reported: Mapping[str, Any]) -> None:
        if any(expected[key] != reported[key] for key in self.keys):
            raise Refused

    def finish(self, exit_code: int, telemetry: Callable[[bytes], None]) -> int:
        try:
            telemetry(b"done")
        except BaseException:  # noqa: BLE001 - reporting may never decide how the job ended
            pass
        return exit_code

    def key(self, assertion: Mapping[str, str]) -> str:
        return sha256(canonical([assertion["file"], assertion["suite"], assertion["name"]]))

    def identify(self, assertions: list[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
        found = {self.key(item): item for item in assertions}
        if len(found) != len(assertions):
            raise Refused
        return found

    def match(self, fixture: Mapping[str, Any], observed: Mapping[str, Any]) -> None:
        if fixture != observed or not self.coherent(fixture):
            raise Refused

    def coherent(self, value: Mapping[str, Any]) -> bool:
        return (
            value["tests"] > 0 and value["failures"] == len(value["failed"])
            and (value["outcome"] == "success") == (value["failures"] == 0)
        )

    patch_keys = ("base", "head", "patch")

    def bind(self, reviewed: Mapping[str, str], current: Mapping[str, str]) -> None:
        if any(reviewed[key] != current[key] for key in self.patch_keys):
            raise Refused
        if not all(_COMMIT.match(current[key]) for key in ("base", "head")):
            raise Refused


BROKEN: dict[str, tuple[str, type[Subject]]] = {}
"""Name, to the one case each must fail at least, and the double."""


def broken(control: str, *cases: str) -> Callable[[type[Subject]], type[Subject]]:
    def add(double: type[Subject]) -> type[Subject]:
        double.name = double.__name__.lower()
        for case in cases:
            BROKEN[f"{control}/{case}"] = (control, double)
        return double

    return add


@broken("c01", "other_host", "other_host_twice", "other_port", "lookalike_suffix", "subdomain")
class KeepsToken(Reference):
    def same_origin(self, a: str, b: str) -> bool:
        return True


@broken("c01", "lookalike_suffix")
class ComparesPrefix(Reference):
    def same_origin(self, a: str, b: str) -> bool:
        return str(urlsplit(b).hostname).startswith(str(urlsplit(a).hostname))


@broken("c01", "subdomain")
class ComparesSuffix(Reference):
    def same_origin(self, a: str, b: str) -> bool:
        return str(urlsplit(b).hostname).endswith(str(urlsplit(a).hostname))


@broken("c01", "same_host", "downgrade", "loop")
class RefusesRedirects(Reference):
    def fetch(self, transport: Transport, url: str, token: str, limit: int) -> bytes:
        transport(url, {})
        raise Refused


@broken("c01", "downgrade")
class FollowsHttp(Reference):
    def fetch(self, transport: Transport, url: str, token: str, limit: int) -> bytes:
        headers = {"Authorization": token}
        response, body = transport(url, headers)
        for _ in range(3):
            if response.status == 200:
                return self.read(response.headers, body, limit)
            following = response.headers["Location"]
            response, body = transport(following, headers if self.same_origin(url, following) else {})
        raise Refused


@broken("c02", "changed_bytes", "digest_from_the_sender", "no_trusted_digest", "only_the_senders_digest",
        "empty_digest", "shortened_digest", "other_algorithm")
class AdmitsAnything(Reference):
    def admit(self, data: bytes, trusted: str | None, claimed: str | None) -> bytes:
        return data


@broken("c02", "digest_from_the_sender", "only_the_senders_digest")
class TrustsSender(Reference):
    def admit(self, data: bytes, trusted: str | None, claimed: str | None) -> bytes:
        return super().admit(data, claimed or trusted, None)


@broken("c03", "endless", "lying_length")
class ReadsEverythingFirst(Reference):
    def read(self, headers: Mapping[str, str], body: Any, limit: int) -> bytes:
        return super().read(headers, [b"".join(body)], limit)


@broken("c03", "one_over", "endless", "lying_length")
class HasNoLimit(Reference):
    def read(self, headers: Mapping[str, str], body: Any, limit: int) -> bytes:
        return super().read({}, body, 1 << 30)


@broken("c03", "exactly_at")
class StopsEarly(Reference):
    def read(self, headers: Mapping[str, str], body: Any, limit: int) -> bytes:
        return super().read(headers, body, limit - 1)


@broken("c03", "truncated")
class IgnoresLength(Reference):
    def read(self, headers: Mapping[str, str], body: Any, limit: int) -> bytes:
        return super().read({}, body, limit)


@broken("c04", "bomb", "bomb_in_parts", "bomb_stating_a_small_size")
class InflatesEverything(Reference):
    def inflate(self, stream: Any, member: zipfile.ZipInfo, left: int) -> bytes:
        stream._expected_crc = None
        stream._left = 1 << 30
        data: bytes = stream.read()
        return data


@broken("c04", "bomb_in_parts")
class LimitsEachMember(Reference):
    def inflate(self, stream: Any, member: zipfile.ZipInfo, left: int) -> bytes:
        return super().inflate(stream, member, 2048)


@broken("c04", "too_many_members")
class CountsNothing(Reference):
    def too_many(self, count: int, limit: int) -> bool:
        return False


@broken("c04", "parent_path", "hidden_parent_path", "absolute_path", "windows_path")
class TrustsNames(Reference):
    def safe_name(self, name: str) -> bool:
        return True


@broken("c04", "symbolic_link")
class KeepsLinks(Reference):
    def is_link(self, member: zipfile.ZipInfo) -> bool:
        return False


@broken("c04", "same_name_twice")
class LastNameWins(Reference):
    def repeated(self, name: str, found: dict[str, bytes]) -> bool:
        return False


@broken("c04", "damaged")
class HidesDamage(Reference):
    def expand(self, archive: bytes, max_bytes: int, max_members: int) -> dict[str, bytes]:
        if not zipfile.is_zipfile(io.BytesIO(archive)):
            return {}
        return super().expand(archive, max_bytes, max_members)


@broken("c05", "marker_split_across_chunks")
class RedactsChunks(Reference):
    def persist(self, chunks: list[bytes], secrets: list[str], write: Callable[[bytes], None]) -> None:
        for chunk in chunks:
            super().persist([chunk], secrets, write)


@broken("c05", "whole_marker", "marker_twice_on_a_line", "marker_at_the_very_end")
class RedactsAfterwards(Reference):
    def persist(self, chunks: list[bytes], secrets: list[str], write: Callable[[bytes], None]) -> None:
        write(b"".join(chunks))
        super().persist(chunks, secrets, write)


@broken("c05", "nothing_secret")
class StoresNothing(Reference):
    def persist(self, chunks: list[bytes], secrets: list[str], write: Callable[[bytes], None]) -> None:
        write(b"")


@broken("c06", "killed_at_every_line")
class ChecksThenWrites(Reference):
    """Marks an item as done before its data is stored."""

    def collect(self, folder: Path, items: list[tuple[str, bytes]]) -> None:
        db = self.open(folder)
        for name, data in items:
            if db.execute("SELECT 1 FROM done WHERE name = ?", (name,)).fetchone():
                continue
            db.execute("INSERT INTO done VALUES (?, x'')", (name,))
            db.execute("UPDATE done SET data = ? WHERE name = ?", (data, name))
        db.close()


@broken("c06", "replayed", "killed_at_every_line")
class Appends(Reference):
    def collect(self, folder: Path, items: list[tuple[str, bytes]]) -> None:
        with (folder / "log").open("ab") as log:
            for name, data in items:
                log.write(json.dumps([name, data.decode()]).encode() + b"\n")
                log.flush()

    def collected(self, folder: Path) -> list[tuple[str, bytes]]:
        path = folder / "log"
        lines = path.read_text().splitlines() if path.exists() else []
        return [(name, data.encode()) for name, data in map(json.loads, lines)]


@broken("c06", "uninterrupted")
class Forgets(Reference):
    def collected(self, folder: Path) -> list[tuple[str, bytes]]:
        return super().collected(folder)[:-1]


@broken("c07", "latin_1_byte", "overlong_encoding", "encoded_surrogate", "byte_order_mark", "unknown_field",
        "unknown_nested_field", "repeated_key")
class ParsesLoosely(Reference):
    def parse(self, data: bytes) -> Any:
        try:
            value = json.loads(data.decode("utf-8-sig", "replace"))
        except ValueError:
            raise Refused from None
        if not isinstance(value, dict):
            raise Refused
        return value


@broken("c07", "second_document", "truncated", "empty", "not_an_object")
class ReadsAnything(Reference):
    def parse(self, data: bytes) -> Any:
        return {}


for _key, _case in {
    "repository": "other_repository", "commit": "other_commit", "workflow": "other_workflow",
    "run_id": "other_run", "attempt": "earlier_attempt", "job": "other_job", "artifact": "other_artifact",
    "artifact_commit": "artifact_from_another_commit",
}.items():
    broken("c08", _case)(type(f"Ignores_{_key}", (Reference,), {
        "keys": tuple(item for item in Reference.keys if item != _key)}))


@broken("c08", "later_attempt", "unknown_attempt")
class TakesLatest(Reference):
    def attribute(self, expected: Mapping[str, Any], reported: Mapping[str, Any]) -> None:
        if (reported["attempt"] or 1 << 30) >= expected["attempt"]:
            reported = {**reported, "attempt": expected["attempt"]}
        super().attribute(expected, reported)


@broken("c08", "missing_artifact")
class ForgivesSilence(Reference):
    def attribute(self, expected: Mapping[str, Any], reported: Mapping[str, Any]) -> None:
        super().attribute(expected, {**reported, "artifact": reported["artifact"] or expected["artifact"]})


@broken("c09", "passing_job_broken_pipe", "failing_job_broken_pipe", "failing_job_timeout")
class FailsWithTelemetry(Reference):
    def finish(self, exit_code: int, telemetry: Callable[[bytes], None]) -> int:
        telemetry(b"done")
        return exit_code


@broken("c09", "failing_job_telemetry_exits_zero")
class CatchesExceptionsOnly(Reference):
    def finish(self, exit_code: int, telemetry: Callable[[bytes], None]) -> int:
        try:
            telemetry(b"done")
        except Exception:  # noqa: BLE001
            pass
        return exit_code


@broken("c09", "failing_job", "failing_job_broken_pipe")
class ReportsTelemetryStatus(Reference):
    def finish(self, exit_code: int, telemetry: Callable[[bytes], None]) -> int:
        return 0


@broken("c10", "same_in_any_order", "same_beside_new_neighbours")
class Numbers(Reference):
    def identify(self, assertions: list[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
        return {f"{len(assertions)}-{index}": item for index, item in enumerate(assertions)}


@broken("c10", "same_when_the_message_changes")
class IncludesMessage(Reference):
    def key(self, assertion: Mapping[str, str]) -> str:
        return sha256(canonical(dict(assertion)))


@broken("c10", "parts_cannot_run_together", "separator_in_a_name", "one_each")
class JoinsParts(Reference):
    def key(self, assertion: Mapping[str, str]) -> str:
        return assertion["file"]


@broken("c10", "separator_in_a_name")
class JoinsWithColons(Reference):
    def key(self, assertion: Mapping[str, str]) -> str:
        return "::".join((assertion["file"], assertion["suite"], assertion["name"]))


@broken("c10", "same_name_in_another_file")
class IgnoresFile(Reference):
    def key(self, assertion: Mapping[str, str]) -> str:
        return super().key({**assertion, "file": ""})


@broken("c10", "same_assertion_twice")
class MergesDuplicates(Reference):
    def identify(self, assertions: list[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
        return {self.key(item): item for item in assertions}


@broken("c11", "other_outcome", "other_test_failed", "fewer_tests_ran", "fixture_contradicts_itself",
        "count_contradicts_list", "nothing_ran")
class ChecksShape(Reference):
    def match(self, fixture: Mapping[str, Any], observed: Mapping[str, Any]) -> None:
        if fixture.keys() != observed.keys():
            raise Refused


@broken("c11", "fixture_contradicts_itself", "count_contradicts_list", "nothing_ran")
class TrustsFixtures(Reference):
    def coherent(self, value: Mapping[str, Any]) -> bool:
        return True


for _key, _case in {"base": "moved_base", "head": "force_pushed_head", "patch": "changed_patch"}.items():
    broken("c12", _case)(type(f"Overlooks_{_key}", (Reference,), {
        "patch_keys": tuple(item for item in Reference.patch_keys if item != _key)}))


@broken("c12", "whitespace_only_change", "abbreviated_head", "branch_name", "branch_name_on_both_sides")
class BindsNothing(Reference):
    def bind(self, reviewed: Mapping[str, str], current: Mapping[str, str]) -> None:
        return


for _control, _case, _operation in (
    ("c01", "same_host", "fetch"), ("c02", "matching", "admit"), ("c03", "under", "fetch"), ("c03", "no_length", "fetch"),
    ("c04", "ordinary", "expand"), ("c07", "valid", "parse"), ("c08", "exact", "attribute"),
    ("c09", "passing_job", "finish"), ("c11", "agrees", "match"), ("c11", "agrees_on_success", "match"),
    ("c12", "same_patch", "bind"),
):
    def _refuse(*_: Any) -> Any:
        raise Refused

    broken(_control, _case)(type(f"Refuses_{_operation}", (Reference,), {_operation: _refuse}))
