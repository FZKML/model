"""Synthetic documents and archives, some of them broken on purpose."""

import io
import struct
import tarfile
import zipfile
import zlib
from typing import Any

from fzkml_common import Record, canonical, load, seal
from parsing import CEILINGS, IMPLEMENTATION, PARSERS, Meter, Outcome, Parsing, Placement, worker_job
from parsing.output import hidden_characters
from source_support import subject
from trust_boundary import Principal
from trust_support import LATER, T0, T1
from worker_support import WorkerWorld

HOLDER = "worker:parse"
TEXT = b"First paragraph,\nsecond line.\n\nSecond paragraph.\n"
MARKDOWN = b"# Title\nIntro text.\n\n```python\n# not a heading\n```\n\n## Next\nEnd.\n"
JSON = b'{\n  "numbers": [1, 2.5],\n  "name": "synthetic"\n}\n'
MEMBERS = {"docs/a.md": b"# A\n", "docs/b.txt": b"B\n", "data.json": b"{}\n", "raw": b"\x00\x01"}


def zipped(members: dict[str, bytes] | None = None, change: Any = None, method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in (MEMBERS if members is None else members).items():
            archive.writestr(zipfile.ZipInfo(name), content, method)
        if change:
            change(archive)
    return buffer.getvalue()


def stored(members: dict[str, bytes] | None = None, change: Any = None) -> bytes:
    """A zip without compression, the only kind whose listing can be compared with the source."""
    return zipped(members, change, zipfile.ZIP_STORED)


def raw_zip(entries: list[dict[str, Any]]) -> bytes:
    """A zip written field by field, for contents no library would write."""
    files = directory = b""
    for item in entries:
        about = struct.pack("<3L", zlib.crc32(item["content"]), len(item["raw"]), len(item["content"]))
        offset = len(files)
        files += struct.pack("<4s5H", b"PK\x03\x04", 20, 0, item["method"], 0, 33) + about
        files += struct.pack("<2H", len(item["local"]), 0) + item["local"] + item["raw"]
        directory += struct.pack("<4s6H", b"PK\x01\x02", 20, 20, 0, item["method"], 0, 33) + about
        directory += struct.pack("<5H2L", len(item["central"]), 0, len(item["comment"]), 0, 0, 0, offset)
        directory += item["central"] + item["comment"]
    count = len(entries)
    return files + directory + struct.pack(
        "<4s4H2LH", b"PK\x05\x06", 0, 0, count, count, len(directory), len(files), 0)


def tarred(members: dict[str, bytes] | None = None, change: Any = None, format: int = tarfile.USTAR_FORMAT) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=format) as archive:
        for name, content in (MEMBERS if members is None else members).items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        if change:
            change(archive)
    return buffer.getvalue()


class ParsingWorld(WorkerWorld):
    def __init__(self, store: str = ":memory:", ledger: str = ":memory:", directory: str | None = None) -> None:
        super().__init__(store, ledger, directory)
        roles = frozenset({"capability_holder", "rights_requester"})
        self.authority.enroll(
            Principal(HOLDER, "processing", roles, "org-p", LATER), "parse", b"parse".ljust(32, b"-"), LATER
        )
        self.seconds = 0.0
        self.parsing = Parsing(self.engine, self.gate, lambda: self.seconds)
        self.documents = 0

    def request(self, source: Record, format: str = "text", parser: str | None = None,
                version: str | None = None, **limits: int) -> Record:
        artifact = source["payload"]["artifact"]
        name = parser or {"zip": "zip_listing", "tar": "tar_listing"}.get(format, format)
        return seal(
            kind="parser.request", subject_id="synthetic:parse", purpose="indexing",
            payload={
                "schema_version": "1.0.0", "format": format, "parser": {
                    "name": name, "version": version or ("2.0.0" if name.endswith("_listing") else "1.0.0")},
                "source": {"identity": subject(source), **artifact}, "limits": {**CEILINGS, **limits},
            },
            actor={"id": HOLDER, "role": "capability_holder"}, policy_epoch=self.store.epoch, created_at=T0,
        )

    def permit(self, request: Record, serial: int = 0, **changes: Any) -> tuple[Any, Any]:
        resource = Parsing.resource(request)
        capability = self.capability(**{
            "holder": HOLDER, "resource": resource, "not_before": T0,
            "expires_at": f"2030-01-01T00:05:{serial:02}Z", **changes,
        })
        return self.speak("parse", "trust.request", {
            "capability": capability["record"]["envelope"]["digest"], "action": capability["record"]["payload"]["action"],
            "resource": resource,
        }), capability

    def rights(self, source: Record, now: str = T1, operation: str = "indexing", **changes: Any) -> Record:
        name = subject(source)[-12:]
        self.grant(source, name, principals=[HOLDER], operations=[operation], **changes)
        artifact = source["payload"]["artifact"]
        return self.engine.decide(self.speak("parse", "rights.request", {
            "operation": operation, "declared_purpose": "internal_research", "audience": "organization",
            "accepted_conditions": [], "sources": [{
                "identity": subject(source), "revision": source["payload"]["revision"],
                "artifact_digest": artifact["digest"],
            }],
        }, "rights_requester"), now)

    def document(self, data: bytes, **more: Any) -> Record:
        self.documents += 1
        return super().source(data, name=f"document-{self.documents}", artifact_class="other", **more)

    def place(self, request: Record, act: Any = None) -> Placement:
        """A mock worker that really parses, but in this test. ``act`` replaces or follows that."""
        image = self.image()
        job = worker_job(request, image["record"]["payload"]["digest"])
        self.parse_in_worker(act)
        return Placement(self.runner, image, self.decide(job, output_bytes=1 << 20))

    def parse_in_worker(self, act: Any = None) -> None:
        def script(workspace: Any, step: Any) -> None:
            step()
            asked = load((workspace / "input" / "request.json").read_bytes())
            wanted = asked["payload"]
            _, parse = PARSERS[wanted["parser"]["name"], wanted["parser"]["version"]]
            data = (workspace / "input" / "source").read_bytes()
            archive = wanted["format"] in ("zip", "tar")
            parts = parse(data, wanted["limits"], Meter(wanted["limits"]["seconds"]))
            document = seal(
                kind="parser.document", subject_id="synthetic:from:worker", purpose="indexing",
                payload={
                    "schema_version": "1.1.0" if archive else "1.0.0", "source": wanted["source"], "format": wanted["format"],
                    "parser": {**wanted["parser"], "implementation": IMPLEMENTATION}, **parts,
                    "hidden_characters": 0 if archive else hidden_characters(data.decode()), "trusted": False,
                },
                actor={"id": "worker:mock", "role": "parser"}, policy_epoch=0, created_at=T0,
            )
            path = workspace / "output" / "document.json"
            path.write_bytes(canonical(document))
            if act:
                act(path, step)

        self.backend.script = script

    def parse(self, data: bytes, format: str = "text", **limits: int) -> Outcome:
        source = self.document(data)
        request = self.request(source, format, **limits)
        return self.parsing.parse(
            request, data, crossing=self.permit(request), rights=self.rights(source), now=T1
        )
