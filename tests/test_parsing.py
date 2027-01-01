"""Parser limits, quarantine, output checks and the permission to parse (#12)."""

import io
import json
import re
import stat
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path
from typing import Any
from unittest import mock

import parsing.service
from fzkml_common import canonical, sha256
from fzkml_common.schema import ROOT
from parsing import CEILINGS, IMPLEMENTATION, PARSERS, check_document, worker_job
from parsing_support import HOLDER, JSON, MARKDOWN, MEMBERS, TEXT, ParsingWorld, raw_zip, stored, tarred, zipped
from source_support import subject
from support import ContractTest, copy, reseal
from trust_support import T1, T2
from worker_support import SOURCE


class Documents(ContractTest):
    def setUp(self) -> None:
        self.world = ParsingWorld()
        self.addCleanup(self.world.close)

    def quarantined(self, reason: str, data: bytes, format: str = "text", **limits: int) -> None:
        """No document comes back, and the receipt says why without quoting the input."""
        outcome = self.world.parse(data, format, **limits)
        payload = outcome.run["payload"]
        self.assertEqual((payload["status"], payload["reason"], payload["output"]), ("QUARANTINED", reason, None))
        self.assertIsNone(outcome.document)

    def payload(self, data: bytes, format: str = "text", **limits: int) -> dict[str, Any]:
        outcome = self.world.parse(data, format, **limits)
        self.assertIsNotNone(outcome.document, outcome.run["payload"]["reason"])
        assert outcome.document is not None
        self.assertEqual(
            outcome.run["payload"]["output"]["digest"], outcome.document["envelope"]["subject"]["digest"]
        )
        payload: dict[str, Any] = outcome.document["payload"]
        return payload


class Text(Documents):
    def test_paragraphs_keep_their_lines(self) -> None:
        segments = self.payload(TEXT)["segments"]
        self.assertEqual([(s["start_line"], s["end_line"], s["text"]) for s in segments], [
            (1, 2, "First paragraph,\nsecond line."), (4, 4, "Second paragraph."),
        ])

    def test_markdown(self) -> None:
        segments = self.payload(MARKDOWN, "markdown")["segments"]
        self.assertEqual([(s["kind"], s["start_line"], s["end_line"]) for s in segments], [
            ("heading", 1, 1), ("paragraph", 2, 2), ("code", 4, 6), ("heading", 8, 8), ("paragraph", 9, 9),
        ])
        self.quarantined("malformed_document", b"```\nnever closed\n", "markdown")

    def test_json(self) -> None:
        self.assertEqual(self.payload(JSON, "json")["segments"][0]["text"], JSON.decode().rstrip("\n"))
        for reason, data in (
            ("malformed_document", b"{"), ("malformed_document", b"{} {}"), ("malformed_document", b'{"a":1,"a":2}'),
            ("malformed_document", b"[NaN]"), ("malformed_document", b""), ("too_deep", b"[" * 200000),
        ):
            with self.subTest(data[:12]):
                self.quarantined(reason, data, "json")

    def test_json_depth_and_output_byte_limits_are_deterministic(self) -> None:
        literal = json.dumps("[" * 200 + '"' + "\\").encode()
        content = b"[" * 128 + literal + b"]" * 128
        self.payload(content + b"\n", "json", segment_bytes=len(content))
        self.quarantined("too_deep", b"[" + content + b"]", "json")
        self.quarantined("output_too_large", content, "json", segment_bytes=len(content) - 1)

    def test_ambiguous_encoding(self) -> None:
        for data in (
            "caf\u00e9".encode("latin-1"), "text".encode("utf-16"), b"\xef\xbb\xbftext", b"a\x00b", b"a\rb",
            b"a\x1b[2Kb", "a\u0085b".encode(), b"\xed\xa0\x80",
        ):
            with self.subTest(data):
                self.quarantined("ambiguous_encoding", data)
        self.assertEqual(len(self.payload(b"a\r\n\r\nb\r\n")["segments"]), 2)

    def test_hidden_characters_are_kept_and_counted(self) -> None:
        payload = self.payload("pay\u202elap\u200b".encode())
        self.assertEqual((payload["hidden_characters"], payload["segments"][0]["text"]), (2, "pay\u202elap\u200b"))

    def test_oversize(self) -> None:
        self.quarantined("output_too_large", b"a\n\nb\n\nc\n", segments=2)
        self.quarantined("output_too_large", b"a" * 11, segment_bytes=10)
        self.quarantined("schema_violation", b"a" * 65537)
        # Each part is within its limit, but together they do not fit in one record.
        self.quarantined("output_too_large", (b"a" * 60000 + b"\n\n") * 20)
        self.refused("input_too_large", self.world.parse, b"a" * 11, input_bytes=10)

    def test_bytes_that_exceed_the_pinned_size_are_refused_before_hashing(self) -> None:
        source = self.world.document(b"a")
        request = self.world.request(source, input_bytes=1)
        crossing, rights = self.world.permit(request), self.world.rights(source)
        with mock.patch.object(parsing.service, "sha256", side_effect=AssertionError("unexpected input hash")):
            self.refused("input_mismatch", self.world.parsing.parse, request, b"a" * 65536,
                         crossing=crossing, rights=rights, now=T1)
        self.refused("limit_too_high", self.world.parse, b"a", input_bytes=CEILINGS["input_bytes"] + 1)

    def test_empty_document(self) -> None:
        self.assertEqual(self.payload(b"")["segments"], [])
        self.assertEqual(self.payload(b"\n \n")["segments"], [])


class Archives(Documents):
    def test_listing(self) -> None:
        listings = [self.payload(make(), format)["members"] for make, format in ((stored, "zip"), (tarred, "tar"))]
        # The same members, at other places.
        for line in (*listings[0], *listings[1]):
            line["offset"] = 0
        self.assertEqual(listings[0], listings[1])
        self.assertEqual(
            [(item["path"], item["size"], item["format"]) for item in listings[0]],
            [("data.json", 3, "json"), ("docs/a.md", 4, "markdown"), ("docs/b.txt", 2, "text"), ("raw", 2, "other")],
        )

    def test_unsafe_paths(self) -> None:
        for name in ("../a", "/etc/a", "a//b", "a/./b", "a\\b", "C:a", "a\u202eb", "nul.txt", "a "):
            for make, format in ((zipped, "zip"), (tarred, "tar")):
                with self.subTest((name, format)):
                    self.quarantined("ambiguous_path", make({name: b"x"}), format)

    def test_duplicate_and_colliding_paths(self) -> None:
        def zip_again(archive: zipfile.ZipFile) -> None:
            with self.assertWarns(UserWarning):
                archive.writestr("raw", b"other")

        def tar_again(archive: tarfile.TarFile) -> None:
            archive.addfile(tarfile.TarInfo("raw"))

        self.quarantined("duplicate_path", zipped(change=zip_again), "zip")
        self.quarantined("duplicate_path", tarred(change=tar_again), "tar")
        for members in ({"A": b"1", "a": b"2"}, {"a": b"1", "a/b": b"2"}):
            self.quarantined("ambiguous_path", zipped(members), "zip")
            self.quarantined("ambiguous_path", tarred(members), "tar")

    def test_directories(self) -> None:
        def directory(name: str) -> tarfile.TarInfo:
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            return info

        members = {"docs/": b"", "docs/a.md": b"# A\n"}
        self.assertEqual(len(self.payload(stored(members), "zip")["members"]), 1)
        self.quarantined("duplicate_path", zipped({"docs": b"file", "docs/": b""}), "zip")
        self.quarantined("ambiguous_path", zipped({"DOCS": b"file", "docs/": b""}), "zip")
        self.quarantined("malformed_document", zipped({"docs/": b"content"}), "zip")
        data = tarred({"docs/a.md": b"# A\n"}, lambda archive: archive.addfile(directory("docs")))
        self.assertEqual(len(self.payload(data, "tar")["members"]), 1)
        self.quarantined("duplicate_path", tarred({"docs": b""}, lambda a: a.addfile(directory("docs"))), "tar")

    def test_links_and_special_files(self) -> None:
        for type in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE):
            info = tarfile.TarInfo("link")
            info.type, info.linkname = type, "/etc/passwd"
            with self.subTest(type):
                self.quarantined("link_or_special", tarred(change=lambda a, i=info: a.addfile(i)), "tar")
        for mode in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFDIR):
            entry = zipfile.ZipInfo("link")
            entry.external_attr = (mode | 0o777) << 16
            with self.subTest(mode):
                self.quarantined("link_or_special", zipped(change=lambda a, e=entry: a.writestr(e, b"x")), "zip")

    def test_nested_archives(self) -> None:
        for name, content in (
            ("inner.zip", b"not really"), ("a.docx", b""), ("a.TAR", b""), ("innocent.txt", zipped()),
            ("innocent.txt", tarred()), ("innocent.txt", b"\n" + zipped()), ("innocent.txt", b"\x1f\x8b\x08"),
        ):
            with self.subTest(name):
                self.quarantined("nested_archive", zipped({name: content}), "zip")
                self.quarantined("nested_archive", tarred({name: content}), "tar")

    def test_expansion(self) -> None:
        self.quarantined("expansion_exceeded", zipped({"a": bytes(1 << 20)}), "zip")
        for make, format in ((zipped, "zip"), (tarred, "tar")):
            self.quarantined("expansion_exceeded", make({"a": b"abc", "b": b"abc"}), format, expanded_bytes=5)
            self.quarantined("too_many_members", make(), format, members=3)

    def test_false_size(self) -> None:
        """A size that hides an expansion bomb from the first check is caught while reading."""
        data = bytearray(zipped({"a": bytes(50000)}))
        directory = data.index(b"PK\x01\x02")
        for offset in (22, directory + 24):
            struct.pack_into("<L", data, offset, 10)
        self.quarantined("malformed_document", bytes(data), "zip")

    def test_hidden_data(self) -> None:
        data = zipped({"a": b"x"})
        self.quarantined("malformed_document", b"MZ hidden program" + data, "zip")
        self.quarantined("hidden_data", zipped(change=lambda a: setattr(a, "comment", b"hidden")), "zip")
        end = data.index(b"PK\x01\x02")
        shifted = bytearray(data[:end] + b"hidden" + data[end:])
        struct.pack_into("<L", shifted, len(shifted) - 6, end + 6)
        self.quarantined("hidden_data", bytes(shifted), "zip")
        self.quarantined("malformed_document", tarred({"a": b"x"}) + b"hidden", "tar")

    def test_hidden_data_inside_an_entry(self) -> None:
        deflate = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = deflate.compress(b"x") + deflate.flush()
        good = {"local": b"a", "central": b"a", "raw": b"x", "content": b"x", "method": 0, "comment": b""}
        self.assertEqual(len(self.payload(raw_zip([good]), "zip")["members"]), 1)
        for name, reason, data in (
            ("after the end", "hidden_data", raw_zip([good]) + b"HIDDEN"),
            ("comment", "hidden_data", raw_zip([{**good, "comment": b"HIDDEN"}])),
            ("after stored", "malformed_document", raw_zip([{**good, "raw": b"xHIDDEN"}])),
            ("after deflated", "hidden_data", raw_zip([{**good, "raw": packed + b"HIDDEN", "method": 8}])),
            ("in a directory", "malformed_document", raw_zip([{
                **good, "local": b"evil", "central": b"docs/", "raw": b"HIDDEN", "content": b""}])),
        ):
            with self.subTest(name):
                self.quarantined(reason, data, "zip")
        padded = bytearray(tarred({"a": b"x"}))
        padded[512 + 1 : 512 + 7] = b"HIDDEN"
        self.quarantined("hidden_data", bytes(padded), "tar")

    def test_the_two_headers_of_a_member_must_agree(self) -> None:
        good = zipped({"a.txt": b"text"})
        extra = good.index(b"PK\x01\x02") + 30
        unlisted = zipped({"evil": b"text"})[:good.index(b"PK\x01\x02") - 1]
        directory = good.index(b"PK\x01\x02")
        shifted = bytearray(unlisted + good)
        shift = len(unlisted)
        struct.pack_into("<L", shifted, shift + directory + 42, shift)
        struct.pack_into("<L", shifted, len(shifted) - 6, shift + directory)
        for name, reason, data in (
            ("flags", "malformed_document", good[:6] + b"\x02" + good[7:]),
            ("method", "malformed_document", good[:8] + b"\x00" + good[9:]),
            ("checksum", "malformed_document", good[:14] + b"\x00\x00\x00\x00" + good[18:]),
            ("name", "malformed_document", good[:30] + b"b" + good[31:]),
            ("extra field", "malformed_document", good[:extra] + b"\x01" + good[extra + 1 :]),
            ("unlisted member", "hidden_data", bytes(shifted)),
            ("comment", "hidden_data", good[:-2] + b"\x01\x00C"),
        ):
            with self.subTest(name):
                self.quarantined(reason, data, "zip")

    def test_a_tar_name_that_tools_read_differently(self) -> None:
        info = tarfile.TarInfo("a.md")
        header = bytearray(info.tobuf(tarfile.GNU_FORMAT))
        header[345:349] = b"docs"
        header[148:156] = b" " * 8
        header[148:156] = b"%06o\0 " % sum(header)
        self.quarantined("unsupported_format", bytes(header) + bytes(10240), "tar")

    def test_two_names_for_one_member(self) -> None:
        name = b"other"
        extra = struct.pack("<HHBL", 0x7075, 5 + len(name), 1, zlib.crc32(b"a")) + name
        entry = zipfile.ZipInfo("a")
        entry.extra = extra
        outcome = self.world.parse(zipped({}, lambda archive: archive.writestr(entry, b"x")), "zip")
        self.assertEqual(outcome.run["payload"]["status"], "QUARANTINED")
        local = bytearray(zipped({"a": b"x"}))
        local[30:31] = b"b"
        self.quarantined("malformed_document", bytes(local), "zip")

    def test_encrypted_and_unsupported(self) -> None:
        data = bytearray(zipped({"a": b"x"}))
        data[data.index(b"PK\x01\x02") + 8] |= 1
        self.quarantined("encrypted", bytes(data), "zip")
        self.quarantined("unsupported_format", zipped(change=lambda a: a.writestr("b", b"x", zipfile.ZIP_BZIP2)), "zip")
        long = {"d/" * 60 + "name.txt": b"x", "e" * 120: b"x"}
        self.quarantined("unsupported_format", tarred(long, format=tarfile.PAX_FORMAT), "tar")
        self.quarantined("unsupported_format", tarred(long, format=tarfile.GNU_FORMAT), "tar")
        compressed = io.BytesIO()
        with tarfile.open(fileobj=compressed, mode="w:gz"):
            pass
        self.quarantined("malformed_document", compressed.getvalue(), "tar")

    def test_damaged_archives(self) -> None:
        # The last tar cut leaves one zero block where two must end the archive.
        for make, format, last in ((zipped, "zip", -1), (tarred, "tar", 4096 + 512)):
            data = make()
            for cut in (*([0] if format == "zip" else []), 1, 100, len(data) // 8, last):
                with self.subTest((format, cut)):
                    self.quarantined("malformed_document", data[:cut], format)
        data = bytearray(tarred())
        data[1024 + 148] ^= 1  # a damaged second header, where the library just stops
        self.quarantined("malformed_document", bytes(data), "tar")
        data = bytearray(zipped({"a": b"synthetic content"}))
        data[33] ^= 0xFF
        self.quarantined("malformed_document", bytes(data), "zip")

    def test_every_single_byte_change_is_contained(self) -> None:
        """Damage gives a quarantine or the same listing rules, never another exception."""
        for make, format in ((zipped, "zip"), (tarred, "tar")):
            original = make({"a.txt": b"synthetic"})
            _, parse = PARSERS[f"{format}_listing", "2.0.0"]
            for position in range(0, min(len(original), 1100)):
                changed = bytearray(original)
                changed[position] ^= 0x41
                try:
                    parse(bytes(changed), CEILINGS, parsing.Meter(10))
                except Exception as error:
                    self.assertEqual(type(error).__name__, "ContractError", (format, position, error))


class Time(Documents):
    def test_verification_timeout_then_valid_retry(self) -> None:
        world = self.world
        for data, format in ((TEXT, "text"), (MARKDOWN, "markdown"), (JSON, "json"), (stored(MEMBERS), "zip")):
            with self.subTest(format=format):
                source = world.document(data)
                request = world.request(source, format, seconds=1)
                rights = world.rights(source)
                output = world.parsing._execute(request["payload"], data)

                def attempt(serial: int) -> Any:
                    return world.parsing.parse(
                        request, data, crossing=world.permit(request, serial), rights=rights, now=T1,
                    )

                # The parser returned valid output. Only the caller's verification clock expires.
                with mock.patch.object(world.parsing, "_execute", return_value=output), mock.patch.object(
                    world.parsing, "monotonic", iter((0.0, 0.1, 0.5, 1.0, 1.1)).__next__,
                ):
                    late = attempt(0)
                self.assertEqual((late.run["payload"]["reason"], late.document), ("time_exceeded", None))
                first, second = attempt(1), attempt(2)
                self.assertIsNotNone(first.document)
                self.assertEqual(first.run["payload"]["output"], second.run["payload"]["output"])

    def test_timeout_then_valid_retry(self) -> None:
        world = self.world
        source = world.document(TEXT)
        request, rights = world.request(source), world.rights(source)

        def attempt(serial: int) -> Any:
            return world.parsing.parse(request, TEXT, crossing=world.permit(request, serial), rights=rights, now=T1)

        with mock.patch.object(world.parsing, "monotonic", iter(range(0, 1000, 20)).__next__):
            late = attempt(0)
        self.assertEqual((late.run["payload"]["reason"], late.document), ("time_exceeded", None))
        first, second = attempt(1), attempt(2)
        self.assertEqual([run.run["payload"]["attempt"] for run in (late, first, second)], [1, 2, 3])
        self.assertEqual(first.run["payload"]["output"], second.run["payload"]["output"])

    def test_unsafe_input_is_not_tried_again(self) -> None:
        world, data = self.world, b"\xff"
        source = world.document(data)
        request, rights = world.request(source), world.rights(source)
        world.parsing.parse(request, data, crossing=world.permit(request), rights=rights, now=T1)
        # Another limit, format or name does not get around it.
        again = world.document(data)
        for serial, (other, allowed) in enumerate((
            (request, rights), (world.request(source, seconds=9), rights),
            (world.request(source, "markdown"), rights), (world.request(again), world.rights(again)),
        ), 1):
            self.refused("quarantined", world.parsing.parse, other, data,
                         crossing=world.permit(other, serial), rights=allowed, now=T1)

    def test_a_different_result_is_quarantined(self) -> None:
        world = self.world
        data = JSON
        source = world.document(data)
        request, rights = world.request(source, "json"), world.rights(source)
        world.parsing.parse(request, data, crossing=world.permit(request), rights=rights, now=T1)
        execute = world.parsing._execute

        def changed(*arguments: Any) -> dict[str, Any]:
            result = execute(*arguments)
            result["segments"][0]["text"] += " "
            return result

        # Everything that is accepted is derived again, so only a changed check can let another result through.
        with mock.patch.object(world.parsing, "_execute", changed), mock.patch.object(parsing.service, "check_document"):
            outcome = world.parsing.parse(request, data, crossing=world.permit(request, 1), rights=rights, now=T1)
        self.assertEqual((outcome.run["payload"]["reason"], outcome.document), ("not_reproducible", None))


class Output(Documents):
    def test_output_is_not_trusted(self) -> None:
        source = self.world.document(TEXT)
        request = self.world.request(source)["payload"]
        document = self.world.parsing._execute(request, TEXT)
        check_document(document, request, TEXT, IMPLEMENTATION)
        first, second = document["segments"]
        for code, change in (
            ("unexpected_output", {"segments": [{**first, "text": "First paragraph, approved."}, second]}),
            ("output_incomplete", {"segments": [second, first]}),
            ("unexpected_output", {"segments": [first, first, second]}),
            ("unexpected_output", {"segments": [first, {**second, "end_line": 9}]}),
            ("output_incomplete", {"segments": [first]}), ("output_incomplete", {"segments": [second]}),
            ("unexpected_output", {"hidden_characters": 1}), ("unexpected_output", {"format": "markdown"}),
            ("unexpected_output", {"source": {**document["source"], "size": 1}}),
            ("unexpected_output", {"parser": {**document["parser"], "implementation": "sha256:" + "0" * 64}}),
            ("unexpected_output", {"members": [{"path": "a", "digest": "sha256:" + "0" * 64, "size": 0, "format": "other"}]}),
            ("schema_violation", {"trusted": True}), ("unknown_field", {"instructions": "run this"}),
        ):
            with self.subTest(change):
                self.refused(code, check_document, {**document, **change}, request, TEXT, IMPLEMENTATION)

    def test_every_label_is_derived_again(self) -> None:
        for data, format in ((MARKDOWN, "markdown"), (JSON, "json"), (TEXT, "text")):
            request = self.world.request(self.world.document(data), format)["payload"]
            document = self.world.parsing._execute(request, data)
            check_document(document, request, data, IMPLEMENTATION)
            document["segments"][0]["kind"] = "code"
            self.refused("unexpected_output", check_document, document, request, data, IMPLEMENTATION)

    def test_output_within_the_limits_of_the_request(self) -> None:
        self.quarantined("output_too_large", TEXT, segments=1)
        source = self.world.document(TEXT + b"\nMore.\n")
        document = self.world.parsing._execute(self.world.request(source)["payload"], TEXT + b"\nMore.\n")
        narrow = self.world.request(source, segments=1)["payload"]
        self.refused("output_too_large", check_document, document, narrow, TEXT + b"\nMore.\n", IMPLEMENTATION)

    def test_a_listing_is_not_trusted(self) -> None:
        data = stored()
        request = self.world.request(self.world.document(data), "zip")["payload"]
        document = self.world.parsing._execute(request, data)
        members = document["members"]
        for code, change in (
            ("unexpected_output", members[::-1]), ("unexpected_output", [members[0], members[0]]),
            ("unexpected_output", [{**members[0], "path": "../a"}, *members[1:]]), ("unexpected_output", members[1:]),
            ("unexpected_output", []), ("unexpected_output", [{**members[0], "digest": members[1]["digest"]}, *members[1:]]),
            ("unexpected_output", [{**members[0], "offset": members[0]["offset"] + 1}, *members[1:]]),
            ("unexpected_output", [{**members[0], "size": 1}, *members[1:]]),
            ("unexpected_output", [{**members[0], "format": "text"}, *members[1:]]),
            ("schema_violation", [{name: value for name, value in members[0].items() if name != "offset"}, *members[1:]]),
        ):
            with self.subTest(change[:1]):
                self.refused(code, check_document, {**document, "members": change}, request, data, IMPLEMENTATION)
        check_document(document, request, data, IMPLEMENTATION)
        self.refused("listing_evidence_missing", check_document, {**document, "schema_version": "1.0.0"}, request, data,
                     IMPLEMENTATION)

    def test_a_crashing_parser_is_quarantined(self) -> None:
        with mock.patch.object(self.world.parsing, "_execute", side_effect=MemoryError):
            self.quarantined("parser_failed", TEXT)


class Permission(Documents):
    def setUp(self) -> None:
        super().setUp()
        self.source = self.world.document(TEXT)
        self.request = self.world.request(self.source)

    def parse(self, **changes: Any) -> Any:
        options = {"crossing": self.world.permit(self.request), "now": T1, **changes}
        if "rights" not in options:
            options["rights"] = self.world.rights(self.source)
        return self.world.parsing.parse(options.pop("request", self.request), options.pop("data", TEXT), **options)

    def test_real_sources_need_a_worker(self) -> None:
        from source_support import identity
        real = self.world.add(identity(
            "acquired_artifact", {"name": "real", "artifact_class": "other"}, "r1", TEXT, ecosystem="web",
        ))
        request = self.world.request(real)
        self.refused("isolation_required", self.world.parsing.parse, request, TEXT,
                     crossing=self.world.permit(request), rights=self.world.rights(real), now=T1)

    def test_exact_bytes(self) -> None:
        self.refused("input_mismatch", self.parse, data=TEXT + b" ")
        # A request that agrees with the bytes, but not with the registered source it names.
        other = b"Not what was registered."
        request = copy(self.request)
        request["payload"]["source"].update(digest=sha256(other), size=len(other))
        request = reseal(request)
        self.refused("input_mismatch", self.parse, request=request, data=other, crossing=self.world.permit(request))
        changed = copy(self.request)
        changed["payload"]["source"]["identity"] = "source:acquired_artifact:" + "0" * 64
        self.refused("unknown_identity", self.parse, request=reseal(changed))

    def test_pinned_parser(self) -> None:
        for name, version in (("text", "1.0.1"), ("text", "2.0.0"), ("pdf", "1.0.0")):
            request = self.world.request(self.source, parser=name, version=version)
            self.refused("parser_not_pinned", self.parse, request=request)
        self.refused("wrong_record_kind", self.parse, request=self.source)
        self.refused("unsupported_format", self.parse, request=self.world.request(self.source, "json", parser="text"))

    def test_capability_is_for_this_request(self) -> None:
        other = self.world.request(self.source, segments=1)
        self.refused("resource_mismatch", self.parse, crossing=self.world.permit(other))
        self.refused("action_mismatch", self.parse, crossing=self.world.permit(self.request, edge="e03", action="index"))
        self.refused("capability_expired", self.parse, now=T2,
                     crossing=self.world.permit(self.request, expires_at="2030-01-01T00:04:00Z"))
        crossing, rights = self.world.permit(self.request), self.world.rights(self.source)
        self.assertIsNotNone(self.parse(crossing=crossing, rights=rights).document)
        self.refused("capability_replayed", self.parse, crossing=crossing, rights=rights)
        self.refused("schema_violation", self.parse, crossing=(None, None), rights=rights)

    def test_rights(self) -> None:
        self.refused("operation_mismatch", self.parse, rights=self.world.rights(self.source, operation="storage"))
        other = self.world.document(b"other")
        self.refused("source_mismatch", self.parse, rights=self.world.rights(other))

    def test_withdrawal_while_parsing(self) -> None:
        rights = self.world.rights(self.source)
        grant = self.world.store.records.history("rights.grant")[-1]
        execute = self.world.parsing._execute

        def withdraw(*arguments: Any) -> Any:
            self.world.withdraw(self.source, grant)
            return execute(*arguments)

        with mock.patch.object(self.world.parsing, "_execute", withdraw):
            self.refused("rights_withdrawn", self.parse, rights=rights)
        self.assertEqual(self.world.store.records.history("parser.run"), [])

    def test_receipt_names_everything_that_would_void_it(self) -> None:
        run = self.parse().run
        self.assertEqual(run["envelope"]["decision"]["invalidated_by"], ["parser_changed", "rights_withdrawn", "source_changed"])
        self.assertEqual(run["payload"]["parser"]["implementation"], IMPLEMENTATION)
        self.assertEqual(run["payload"]["isolation"], "in_process_synthetic")
        self.assertNotIn("paragraph", canonical(run).decode())
        self.assertEqual(run["payload"]["source"]["identity"], subject(self.source))


class Worker(Documents):
    def test_the_same_parse_as_a_worker_job(self) -> None:
        """The job fits the profile of #21, and what the mock returns passes the same check."""
        world = self.world
        request = world.request(world.document(TEXT))
        image = world.image()
        job = worker_job(request, image["record"]["payload"]["digest"])
        files = {"request.json": canonical(request), "source": TEXT}
        document = world.parsing._seal_document(world.parsing._execute(request["payload"], TEXT), request, T1)
        world.backend.script = lambda w, step: (Path(w) / "output" / "document.json").write_bytes(canonical(document))
        decision = world.decide(job, output_bytes=1 << 20)
        outcome = world.go(job, image, files, decision)
        self.assertEqual((outcome.state, outcome.reason), ("SUCCEEDED", "output_accepted"))
        check_document(document["payload"], request["payload"], TEXT, IMPLEMENTATION)
        self.assertNotIn(SOURCE, outcome.outputs.values())
        self.assertEqual(request["envelope"]["actor"]["id"], HOLDER)

    def test_limit_table_matches_the_code(self) -> None:
        text = (ROOT / "src/parsing/README.md").read_text()
        documented = {name: int(value.replace(",", "")) for name, value in
                      re.findall(r"^\| `([a-z_]+)` \| ([0-9,]+) \|", text, re.M)}
        self.assertEqual(documented, CEILINGS)
        self.assertEqual(len(MEMBERS), 4)
