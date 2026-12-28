"""A listing is compared with a second reading of the archive that unpacks nothing (#12)."""

import io
import random
import struct
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, canonical, load
from parsing import CEILINGS, PARSERS, Meter
from parsing.listing import read_listing
from parsing_support import MEMBERS, raw_zip, stored, tarred, zipped
from support import ContractTest, reseal

from test_parsing_worker import ThroughWorker

MAKERS: tuple[tuple[Callable[..., bytes], str], ...] = ((stored, "zip"), (tarred, "tar"))


def second(data: bytes, format: str, **limits: int) -> Any:
    return read_listing(data, format, {**CEILINGS, **limits}, Meter(10))


def first(data: bytes, format: str, **limits: int) -> Any:
    _, parse = PARSERS[f"{format}_listing", "2.0.0"]
    return parse(data, {**CEILINGS, **limits}, Meter(10))["members"]


class SecondReading(ContractTest):
    def test_both_readings_agree(self) -> None:
        for members in (MEMBERS, {"a": b""}, {"docs/": b"", "docs/a": bytes(1000)}, {"\u00e9.txt": b"x"},
                        {"d" * 90 + "/" + "f" * 90: b"long name"}):
            for make, format in MAKERS:
                if format == "tar" and "docs/" in members:
                    continue
                data = make(members)
                with self.subTest((format, list(members)[0][:9])):
                    self.assertEqual(second(data, format), first(data, format))
        directory = tarfile.TarInfo("docs")
        directory.type = tarfile.DIRTYPE
        data = tarred({"docs/a": b"1"}, lambda archive: archive.addfile(directory))
        self.assertEqual(second(data, "tar"), first(data, "tar"))

    def test_every_offset_leads_to_the_member(self) -> None:
        for make, format in MAKERS:
            data = make()
            self.assertEqual({item["path"]: data[item["offset"] : item["offset"] + item["size"]]
                              for item in second(data, format)}, MEMBERS)

    def test_what_cannot_be_checked(self) -> None:
        self.refused("listing_not_verifiable", second, zipped(), "zip")
        later = io.BytesIO()

        class Stream(io.RawIOBase):
            def writable(self) -> bool:
                return True

            def write(self, data: Any) -> int:
                return later.write(data)

        with zipfile.ZipFile(Stream(), "w") as archive:  # type: ignore[arg-type]
            archive.writestr("a", b"sizes only after the content")
        self.refused("listing_not_verifiable", second, later.getvalue(), "zip")
        for format in ("7z", "rar", "tar.gz", "text"):
            self.refused("listing_not_verifiable", second, b"", format)

    def test_unsafe_archives(self) -> None:
        for reason, members in (
            ("ambiguous_path", {"../a": b""}), ("ambiguous_path", {"/a": b""}), ("ambiguous_path", {"a\\b": b""}),
            ("ambiguous_path", {"A": b"", "a": b""}), ("ambiguous_path", {"a": b"", "a/b": b""}),
            ("nested_archive", {"inner.tar": b""}), ("nested_archive", {"a": zipped()}), ("nested_archive", {"a": tarred()}),
            ("nested_archive", {"a": b"\x1f\x8b\x08"}),
        ):
            for make, format in MAKERS:
                with self.subTest((format, members)):
                    self.refused(reason, second, make(members), format)
        for make, format in MAKERS:
            self.refused("too_many_members", second, make(), format, members=3)
            self.refused("expansion_exceeded", second, make(), format, expanded_bytes=10)

        def again(archive: Any) -> None:
            if isinstance(archive, tarfile.TarFile):
                archive.addfile(tarfile.TarInfo("raw"))
            else:
                with self.assertWarns(UserWarning):
                    archive.writestr("raw", b"other", zipfile.ZIP_STORED)

        for make, format in MAKERS:
            self.refused("duplicate_path", second, make(change=again), format)

    def test_links(self) -> None:
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            info = tarfile.TarInfo("link")
            info.type, info.linkname = kind, "/etc/passwd"
            self.refused("link_or_special", second, tarred(change=lambda a, i=info: a.addfile(i)), "tar")
        for mode in (0o120777, 0o010644, 0o040755):
            entry = zipfile.ZipInfo("link")
            entry.external_attr = mode << 16
            self.refused("link_or_special", second, stored(change=lambda a, e=entry: a.writestr(e, b"x")), "zip")
        # A plain file that also names a target. Some tools would follow it.
        info = tarfile.TarInfo("file")
        info.linkname = "/etc/passwd"
        self.refused("hidden_data", second, tarred(change=lambda a: a.addfile(info)), "tar")

    def test_two_places_that_disagree(self) -> None:
        good = {"raw": b"x", "local": b"a", "central": b"a", "content": b"x", "method": 0, "comment": b""}
        self.assertEqual(len(second(raw_zip([good]), "zip")), 1)
        for reason, data in (
            ("malformed_document", raw_zip([{**good, "central": b"b"}])),
            ("malformed_document", raw_zip([{**good, "raw": b"xHIDDEN"}])),
            ("malformed_document", raw_zip([{**good, "content": b"y"}])),
            ("hidden_data", raw_zip([{**good, "comment": b"HIDDEN"}])), ("hidden_data", raw_zip([good]) + b"HIDDEN"),
            ("hidden_data", b""), ("hidden_data", b"MZ" + raw_zip([good])),
        ):
            with self.subTest(data[:40]):
                self.refused(reason, second, data, "zip")
        two = raw_zip([good, {**good, "local": b"b", "central": b"b"}])
        # The directory forgets the second member.
        start = two.index(b"PK\x01\x02")
        entry = two[start : two.index(b"PK\x01\x02", start + 1)]
        end = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1, len(entry), start, 0)
        self.refused("hidden_data", second, two[:start] + entry + end, "zip")

    def test_damage_never_gives_another_listing(self) -> None:
        """Whatever is changed: a listing that both readings accept is the same one."""
        chance = random.Random(12)
        for make, format in MAKERS:
            original = make({"docs/a.txt": b"synthetic", "b": b"more"})
            accepted = 0
            positions = [*range(min(len(original), 1600)), *(chance.randrange(len(original)) for _ in range(300))]
            for position in positions:
                data = bytearray(original)
                data[position] ^= chance.randrange(1, 256)
                if chance.random() < 0.3:
                    data[chance.randrange(len(data))] ^= 1 << chance.randrange(8)
                found: list[Any] = []
                for read in (first, second):
                    try:
                        found.append(read(bytes(data), format))
                    except ContractError:
                        found.append(None)
                if None not in found:
                    accepted += 1
                    self.assertEqual(found[0], found[1], (format, position))
            self.assertGreater(accepted, 0)


class WorkerListing(ThroughWorker):
    def lies(self, reason: str, lie: Callable[[dict[str, Any]], object], format: str) -> None:
        """The worker's output is well formed and wrong. Nothing leaves, and the source is not tried again."""
        def act(path: Path, step: Any) -> None:
            record = load(path.read_bytes())
            lie(record["payload"])
            path.write_bytes(canonical(reseal(record)))

        make = dict((name, maker) for maker, name in MAKERS)[format]
        data = make({**MEMBERS, "serial": str(self.world.documents).encode()})
        source = self.world.document(data)
        outcome = self.parse(data, format, act, source)
        run = outcome.run["payload"]
        self.assertEqual((run["reason"], outcome.document, run["output"]), (reason, None, None))
        self.refused("quarantined", self.parse, data, format, source=source, serial=1)

    def test_a_worker_that_lies(self) -> None:
        def drop(payload: dict[str, Any]) -> None:
            del payload["members"][1]

        def invent(payload: dict[str, Any]) -> None:
            payload["members"].append({**payload["members"][0], "path": "zzz"})

        def swap(payload: dict[str, Any]) -> None:
            one, two = payload["members"][:2]
            one["digest"], two["digest"] = two["digest"], one["digest"]

        def place(payload: dict[str, Any]) -> None:
            payload["members"][0]["offset"] += 1

        def forget(payload: dict[str, Any]) -> None:
            del payload["members"][0]["offset"]

        def older(payload: dict[str, Any]) -> None:
            payload["schema_version"] = "1.0.0"
            for item in payload["members"]:
                del item["offset"]

        for _, format in MAKERS:
            for lie in (drop, invent, swap, place):
                with self.subTest((format, lie.__name__)):
                    self.lies("unexpected_output", lie, format)
            self.lies("schema_violation", forget, format)
            self.lies("listing_evidence_missing", older, format)

    def test_a_worker_that_hides_an_unsafe_archive(self) -> None:
        """It reports a harmless listing for an archive it should have refused."""
        world = self.world
        for number, (reason, data, format) in enumerate((
            ("ambiguous_path", stored({"../a": b"x"}), "zip"), ("ambiguous_path", tarred({"../a": b"x"}), "tar"),
            ("nested_archive", tarred({"a": zipped()}), "tar"), ("listing_not_verifiable", zipped({"a": b"x"}), "zip"),
        )):
            source, harmless = world.document(data), tarred({"a": b"x"})
            request = world.request(source, format)
            place = world.place(request)

            def script(workspace: Path, step: Any, request: Any = request, harmless: bytes = harmless) -> None:
                step()
                payload = world.parsing._execute(world.request(world.document(harmless), "tar")["payload"], harmless)
                wanted = request["payload"]
                payload |= {"source": wanted["source"], "format": wanted["format"],
                            "parser": {**payload["parser"], **wanted["parser"]}}
                record = world.parsing._seal_document(payload, request, world.time)
                (workspace / "output" / "document.json").write_bytes(canonical(record))

            world.backend.script = script
            with self.subTest(reason):
                outcome = world.parsing.parse(
                    request, data, crossing=world.permit(request, number), rights=world.rights(source), now=world.time,
                    worker=place)
                self.assertEqual((outcome.run["payload"]["reason"], outcome.document), (reason, None))


del ThroughWorker
