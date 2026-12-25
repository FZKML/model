"""Handling of artifact and log bytes, switched off. See EVIDENCE.md (#26).

Nothing in the collector imports this module, and it fetches nothing: a caller must already hold the bytes.
"""

import base64
import io
import json
import re
import threading
import zipfile
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple
from urllib.parse import quote_from_bytes

from fzkml_common import ContractError, Record, canonical, parse_time, payload_digest, reference, seal, sha256, verify
from parsing.archives import list_zip
from parsing.limits import CEILINGS, Meter

__all__ = ["Finished", "Redactor", "admit", "expand", "finish", "identify", "match", "persist", "process"]

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


def admit(data: bytes, trusted: str | None) -> bytes:
    """Bytes are accepted by a full digest that came from trusted metadata. A digest sent with them has no place here."""
    if not isinstance(trusted, str) or not _DIGEST.match(trusted):
        raise ContractError("digest_unknown")
    if sha256(data) != trusted:
        raise ContractError("digest_mismatch")
    return data


def expand(archive: bytes, *, max_bytes: int, max_members: int, seconds: int = 10) -> dict[str, bytes]:
    """Unpack a ZIP in memory, or refuse all of it. Each member was counted and checked before any is returned."""
    if len(archive) > CEILINGS["input_bytes"]:
        raise ContractError("too_large")
    limits = {**CEILINGS, "expanded_bytes": min(max_bytes, CEILINGS["expanded_bytes"]), "members": min(max_members, CEILINGS["members"])}
    listed = list_zip(archive, limits, Meter(seconds))["members"]
    found = {}
    # The strict reader has bounded every size and refused every ambiguous name. It returns digests, not content.
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        for item in listed:
            with opened.open(item["path"]) as stream:
                found[item["path"]] = admit(stream.read(item["size"] + 1), item["digest"])
    return found


# Redaction.

MARK, WITHHELD = b"[redacted]", b"[line withheld]"
MAX_LINE = 1 << 16
MIN_SECRET = 6
_ESCAPE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CONTROL = bytes(set(range(32)) - {9}) + b"\x7f"
_BEGIN, _END = b"-----BEGIN ", b"-----END "
_SHAPE = re.compile(
    rb"gh[opsur]_[A-Za-z0-9]{16,}|github_pat_\w+|glpat-[\w-]+|xox[abeprs]-[\w-]+|A[KS]IA[0-9A-Z]{12,}|\bsk-[\w-]{16,}"
    rb"|eyJ[\w-]{8,}\.[\w.-]+|synthetic[-_ ]secret[\w-]*|(?<=://)[^/\s@]+(?=@)"
)
_NAMED = re.compile(
    rb"(?i)(?:password|passwd|secret|token|api[_-]?key|authorization|witness)[\"']?\s*[=:]\s*"
    rb"((?:(?:bearer|basic|token)\s+)?(?:\"[^\"]*\"?|'[^']*'?|\S+))"
)


def _forms(secret: bytes) -> set[bytes]:
    """The ways one line of a secret is usually printed."""
    text = secret.decode("utf-8", "surrogateescape")
    quoted = quote_from_bytes(secret, safe="").encode()
    found = {
        secret, json.dumps(text)[1:-1].encode(), json.dumps(text, ensure_ascii=False)[1:-1].encode("utf-8", "surrogateescape"),
        quoted, re.sub(rb"%..", lambda item: item[0].lower(), quoted), secret.hex().encode(), secret.hex().upper().encode(),
    }
    for before in range(3):  # Base64 of a longer text shows a secret in one of three alignments.
        sure = slice((0, 2, 3)[before], (before + len(secret)) * 8 // 6)
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            found.add(encode(b"\0" * before + secret)[sure])
    return found


class Redactor:
    """Masks a text stream line by line. Only finished lines come out, so a secret cannot hide between two chunks."""

    def __init__(self, secrets: Iterable[str]) -> None:
        self.redacted = self.withheld = 0
        self._waiting, self._skipping, self._block = b"", False, False
        forms: set[bytes] = set()
        for secret in secrets:
            lines = [line.strip() for line in secret.encode("utf-8", "surrogateescape").translate(None, b"\r\0").split(b"\n")]
            if not any(lines) or any(len(line) < MIN_SECRET and re.search(rb"\w", line) for line in lines):
                raise ContractError("secret_too_short")  # Masking it would mask everything, or nothing useful.
            forms.update(form for line in lines if len(line) >= MIN_SECRET for form in _forms(line))
        if any(form in MARK + b"\n" + WITHHELD for form in forms):
            raise ContractError("secret_unusable")
        self._forms = tuple(sorted(forms))

    def feed(self, chunk: bytes) -> bytes:
        out = []
        first, *rest = chunk.split(b"\n")
        self._hold(first)
        for part in rest:
            out.append(self._line() + b"\n")
            self._hold(part)
        return b"".join(out)

    def close(self) -> bytes:
        return self._line() if self._waiting or self._skipping else b""

    def _hold(self, part: bytes) -> None:
        if len(self._waiting) + len(part) > MAX_LINE:
            self._waiting, self._skipping = b"", True
        else:
            self._waiting += part

    def _line(self) -> bytes:
        # Colours and control bytes go first: they can stand in the middle of a secret.
        line = _ESCAPE.sub(b"", self._waiting).translate(None, _CONTROL)
        hide = self._skipping or self._block
        self._waiting, self._skipping = b"", False
        if _BEGIN in line:
            hide, self._block = True, _END not in line[line.rindex(_BEGIN):]
        elif _END in line:
            self._block = False
        if hide:
            self.withheld += 1
            return WITHHELD
        spans = [item.span() for item in _SHAPE.finditer(line)] + [item.span(1) for item in _NAMED.finditer(line)]
        for form in self._forms:
            at = line.find(form)
            while at >= 0:
                spans.append((at, at + len(form)))
                at = line.find(form, at + 1)
        if not spans:
            return line
        self.redacted += 1
        out, position = [], 0
        for start, end in sorted(spans):
            if start >= position:  # Otherwise it overlaps the one before, and only its rest is new.
                out += [line[position:start], MARK]
            position = max(position, end)
        return b"".join([*out, line[position:]])


def persist(chunks: Iterable[bytes], secrets: Iterable[str], write: Callable[[bytes], None]) -> Redactor:
    """Store a log through ``write``. Nothing is written before it is masked, and a broken stream loses its last line."""
    redactor = Redactor(secrets)
    for chunk in chunks:
        if ready := redactor.feed(chunk):
            write(ready)
    if ready := redactor.close():
        write(ready)
    return redactor


# Telemetry.

class Finished(NamedTuple):
    exit_code: int
    reported: bool


def finish(exit_code: int, report: Callable[[bytes], None], *, seconds: float = 5) -> Finished:
    """End a job with its own exit code, whatever the report does: raise, exit or never return."""
    sent: list[bool] = []

    def run() -> None:
        try:
            report(canonical({"exit_code": exit_code}))
        except BaseException:  # noqa: BLE001 - SystemExit is one of the ways a reporter ends a job
            return
        sent.append(True)

    worker = threading.Thread(target=run, daemon=True)
    try:
        worker.start()
    except RuntimeError:  # No thread to be had. The job still ended as it did.
        return Finished(exit_code, False)
    worker.join(seconds)
    return Finished(exit_code, bool(sent))


# Meaning.

def identify(assertions: Iterable[Mapping[str, str]]) -> dict[str, Mapping[str, str]]:
    """An id from file, suite and name only. Order, neighbours and the message do not change it."""
    found: dict[str, Mapping[str, str]] = {}
    for item in assertions:
        parts = {key: item.get(key) for key in ("file", "suite", "name")}
        if not all(isinstance(part, str) and part for part in parts.values()):
            raise ContractError("assertion_unnamed")
        key = payload_digest(parts)
        if key in found:
            raise ContractError("duplicate_assertion")
        found[key] = item
    return found


def match(fixture: Mapping[str, Any], observed: Mapping[str, Any]) -> None:
    """A result must be possible, and be the one its fixture describes. Its shape alone shows neither."""
    for value, code in ((fixture, "contradictory_fixture"), (observed, "contradictory_result")):
        if not _possible(value):
            raise ContractError(code)
    if {**fixture, "failed": sorted(fixture["failed"])} != {**observed, "failed": sorted(observed["failed"])}:
        raise ContractError("fixture_mismatch")


def _possible(value: Mapping[str, Any]) -> bool:
    if value.keys() != {"outcome", "tests", "failures", "failed"} or not isinstance(value["failed"], list):
        return False
    tests, failures, failed = value["tests"], value["failures"], value["failed"]
    return (
        type(tests) is int and type(failures) is int and all(isinstance(name, str) and name for name in failed)
        and 0 < tests and failures <= tests and failures == len(failed) == len(set(failed))
        and value["outcome"] == ("failure" if failures else "success")
    )


# All of it together.

def process(
    receipt: Record, artifact_id: int, data: bytes, *, at: str, secrets: Iterable[str], write: Callable[[str, bytes], None],
    max_bytes: int = 16 << 20, max_members: int = 500, enabled: bool = False,
) -> Record:
    """Admit, unpack, mask and store one artifact of a complete receipt. The record holds no content.

    ``enabled`` is an argument and nothing else: no setting, variable or command line turns this on.
    """
    if enabled is not True:
        raise ContractError("processing_disabled")
    verify(receipt)
    if receipt["envelope"]["kind"] != "ci_receipt.receipt":
        raise ContractError("unknown_kind")
    if receipt["payload"]["collection"]["state"] != "COMPLETE":
        raise ContractError("receipt_not_complete")
    artifact = next((item for item in receipt["payload"]["artifacts"] if item["id"] == artifact_id), None)
    if artifact is None:
        raise ContractError("artifact_unknown")
    if artifact["expired"] or artifact["expires_at"] is None or parse_time(artifact["expires_at"]) <= parse_time(at):
        raise ContractError("artifact_expired")
    known = list(secrets)
    members, ready = [], []
    for path, content in expand(admit(data, artifact["digest"]), max_bytes=max_bytes, max_members=max_members).items():
        kept: list[bytes] = []
        if persist([path.encode()], known, kept.append).redacted or kept != [path.encode()]:
            raise ContractError("secret_in_name")
        row = {"path": path, "status": "WITHHELD", "digest": None, "bytes": None, "lines_redacted": 0, "lines_withheld": 0}
        if _is_text(content):  # Anything else could hold a secret in a form that no search finds.
            kept = []
            done = persist([content], known, kept.append)
            masked = b"".join(kept)
            row |= {"status": "REDACTED" if done.redacted or done.withheld else "KEPT", "digest": sha256(masked), "bytes": len(masked),
                    "lines_redacted": done.redacted, "lines_withheld": done.withheld}
            ready.append((path, masked))
        members.append(row)
    result = seal(
        kind="ci_receipt.processed", subject_id=f"processed:{artifact['digest']}",
        payload={"schema_version": "1.0.0", "artifact": {key: artifact[key] for key in ("id", "name", "digest")}, "members": members},
        purpose="evidence", actor={"id": "tool:ci-evidence", "role": "producer"}, policy_epoch=0, created_at=at,
        inputs=[reference("receipt", receipt)], outcome="NO_DECISION",
        reasons=["content_not_judged", *([] if known else ["no_known_secrets"])],
        invalidated_by=["artifact_changed", "redaction_rules_changed"],
    )
    for path, masked in ready:  # Only now, when every member has passed.
        write(path, masked)
    return result


def _is_text(content: bytes) -> bool:
    try:
        return "\0" not in content.decode("utf-8")
    except UnicodeDecodeError:
        return False
