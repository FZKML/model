"""Artifact and log bytes: refused unless trusted, bounded, masked, and never fetched here (#26)."""

import ast
import base64
import io
import json
import random
import threading
import time
import unittest
import unittest.mock
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import ci_collector
from ci_collector import evidence
from ci_collector.evidence import MARK, MAX_LINE, WITHHELD, Redactor, admit, expand, finish, identify, match, persist, process
from fzkml_common import sha256
from gen.ci_processed import FILES, LATER, SECRET, packed, processed, receipt
from gen.ci_receipt import AFTER
from support import ContractTest, note, reseal

PACKAGE = Path(ci_collector.__file__).parent


def masked(*chunks: bytes, secrets: tuple[str, ...] = (SECRET,)) -> bytes:
    out: list[bytes] = []
    persist(chunks, secrets, out.append)
    return b"".join(out)


class SwitchedOff(ContractTest):
    def test_disabled_unless_the_caller_says_so(self) -> None:
        for value in (False, None, 1, "true"):
            self.refused("processing_disabled", processed, enabled=value)
        data = packed(FILES)
        self.refused("processing_disabled", process, receipt(data), 9, data, at=AFTER, secrets=[], write=print)

    def test_the_collector_does_not_use_it_and_it_cannot_fetch(self) -> None:
        def imports(path: Path) -> set[str]:
            names: set[str] = set()
            for item in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(item, ast.Import):
                    names |= {name.name for name in item.names}
                elif isinstance(item, ast.ImportFrom):
                    names |= {f"{item.module or ''}.{name.name}" for name in item.names}
            return names

        for path in PACKAGE.glob("*.py"):
            if path.name != "evidence.py":
                self.assertFalse([name for name in imports(path) if "evidence" in name.split(".")], path.name)
        used = {name.split(".")[0] for name in imports(PACKAGE / "evidence.py")}
        self.assertFalse(used & {"os", "subprocess", "socket", "http", "ssl", "pathlib", "shutil", "tempfile"})
        self.assertFalse([name for name in imports(PACKAGE / "evidence.py") if name.startswith(("urllib.request", "ci_collector"))])


class Admit(ContractTest):
    def test_only_the_trusted_digest(self) -> None:
        self.assertEqual(admit(b"x", sha256(b"x")), b"x")
        self.refused("digest_mismatch", admit, b"y", sha256(b"x"))
        good = sha256(b"x")
        for digest in (None, "", good[:-1], good.upper(), good + "\n", good[7:], "sha512:" + good[7:], good.encode()):
            self.refused("digest_unknown", admit, b"x", digest)


class Expand(ContractTest):
    def open(self, data: bytes, **limits: Any) -> dict[str, bytes]:
        return expand(data, **{"max_bytes": 4096, "max_members": 4, **limits})

    def test_content_and_limits(self) -> None:
        self.assertEqual(self.open(packed(FILES)), FILES)
        full = random.Random(1).randbytes(4096)
        self.assertEqual(self.open(packed({"a": full}))["a"], full)
        self.refused("expansion_exceeded", self.open, packed({"a": full + b"c"}))
        self.refused("expansion_exceeded", self.open, packed({"a": bytes(4096)}))  # by its ratio
        self.refused("too_many_members", self.open, packed({str(index): b"" for index in range(5)}))
        self.refused("too_large", self.open, bytes((8 << 20) + 1))
        self.refused("time_exceeded", self.open, packed(FILES), seconds=0)

    def test_a_caller_cannot_raise_the_ceilings(self) -> None:
        many = packed({str(index): b"" for index in range(2001)})
        self.refused("too_many_members", self.open, many, max_members=1 << 30)

    def test_an_archive_in_an_archive(self) -> None:
        self.refused("nested_archive", self.open, packed({"a.bin": packed({"b": b"1"})}))

    def test_damage_never_gives_part_of_the_members(self) -> None:
        data = packed(FILES)
        pick = random.Random(26)
        for _ in range(150):
            bad = bytearray(data)
            bad[pick.randrange(len(bad))] ^= 1 << pick.randrange(8)
            try:
                found = self.open(bytes(bad))
            except evidence.ContractError:
                continue
            # Only a timestamp or version byte can change without harm. The content is whole.
            self.assertEqual(sorted(found.values()), sorted(FILES.values()))


class Redaction(ContractTest):
    def test_every_split_gives_the_same_text(self) -> None:
        text = f"one {SECRET} two\n\x1b[31mpassword: hunter2\x1b[0m\nlast token=abc".encode()
        whole = masked(text)
        self.assertEqual(whole, b"one [redacted] two\npassword: [redacted]\nlast token=[redacted]")
        for at in range(len(text) + 1):
            self.assertEqual(masked(text[:at], text[at:]), whole)
        self.assertEqual(masked(*(bytes([byte]) for byte in text)), whole)

    def test_no_write_ever_holds_the_secret(self) -> None:
        pick = random.Random(5)
        for _ in range(200):
            text = "".join(pick.choice([SECRET, "x", " ", "\n", "\x1b[1m", "é"]) for _ in range(20)).encode()
            cuts = sorted(pick.randrange(len(text) + 1) for _ in range(4))
            out: list[bytes] = []
            persist([text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)], strict=True)], [SECRET], out.append)
            self.assertNotIn(SECRET.encode(), b"".join(out))
            self.assertEqual(b"".join(out).count(b"x"), text.count(b"x"))

    def test_other_ways_to_print_it(self) -> None:
        secret = 'pa"ss/wörd+1?>'
        raw = secret.encode()
        forms = [raw, json.dumps(secret).encode(), json.dumps(secret, ensure_ascii=False).encode(), quote(secret, safe="").encode(),
                 quote(secret, safe="").lower().encode() if quote(secret, safe="").isupper() else raw.hex().encode(), raw.hex().upper().encode()]
        for form in forms:
            out = masked(b"a " + form + b" z", secrets=(secret,))
            self.assertIn(MARK, out, form)
            self.assertNotIn(form.strip(b'"'), out)
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            for before in range(4):
                for after in range(3):
                    text = encode(b"~" * before + raw + b"~" * after)
                    out = masked(text, secrets=(secret,))
                    self.assertIn(MARK, out)
                    # What is left is only the edges, which also hold bits of the neighbours.
                    self.assertLessEqual(len(out) - len(MARK), 12)

    def test_percent_escapes_in_small_letters(self) -> None:
        self.assertEqual(masked(b"x=a%2fb%2fc%3fd", secrets=("a/b/c?d",)), b"x=" + MARK)

    def test_control_bytes_inside_a_secret(self) -> None:
        for joint in (b"\x1b[0m", b"\x00", b"\r", b"\x08", b"\x7f", b"\x1b]0;title\x07"):
            self.assertEqual(masked(SECRET[:5].encode() + joint + SECRET[5:].encode()), MARK)
        self.assertEqual(masked(b"a\tb\n"), b"a\tb\n")

    def test_overlaps(self) -> None:
        self.assertEqual(masked(b"abcabcabcab!", secrets=("abcabcab",)), MARK + b"!")
        self.assertEqual(masked(b"-123456789-", secrets=("1234567", "456789")), b"-" + MARK + b"-")
        self.assertEqual(masked(b"-123456789012-", secrets=("123456789012", "345678")), b"-" + MARK + b"-")

    def test_a_secret_with_several_lines(self) -> None:
        out = masked(b"first-part\nmiddle\nsecond-part\n", secrets=("first-part\r\n{\nsecond-part\n",))
        self.assertEqual(out, MARK + b"\nmiddle\n" + MARK + b"\n")
        self.assertEqual(masked(b"abc\rdefgh", secrets=("abc\rdefgh",)), MARK)

    def test_known_shapes(self) -> None:
        for text in ("ghp_" + "A" * 36, "github_pat_" + "A" * 22, "AKIA" + "A" * 16, "xoxb-1234567890", "glpat-" + "a" * 20,
                     "sk-" + "a" * 20, "eyJhbGciOiJI.eyJzdWIiOiIx.c2ln", "synthetic-secret-1"):
            self.assertEqual(masked(f"a {text} z".encode(), secrets=()), b"a " + MARK + b" z", text)
        self.assertEqual(masked(b"https://me:pw@host.invalid/x", secrets=()), b"https://" + MARK + b"@host.invalid/x")
        self.assertEqual(masked(b"Authorization: Bearer abc.def ok", secrets=()), b"Authorization: " + MARK + b" ok")
        self.assertEqual(masked(b'{"api_key": "two words", "n": 1}', secrets=()), b'{"api_key": ' + MARK + b', "n": 1}')
        self.assertEqual(masked(b"12 tokens passed", secrets=()), b"12 tokens passed")

    def test_key_blocks_are_withheld_whole(self) -> None:
        block = b"a\n-----BEGIN PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----\nb\n"
        self.assertEqual(masked(block), b"a\n" + (WITHHELD + b"\n") * 3 + b"b\n")
        self.assertEqual(masked(b"-----BEGIN X-----\nMII\nnever ended"), b"\n".join([WITHHELD] * 3))
        self.assertEqual(masked(b"x -----BEGIN X----- MII -----END X-----\nb"), WITHHELD + b"\nb")

    def test_long_lines_are_withheld_and_memory_is_bounded(self) -> None:
        redactor = Redactor([SECRET])
        for _ in range(40):
            self.assertEqual(redactor.feed(b"y" * 4096), b"")
            self.assertLessEqual(len(redactor._waiting), MAX_LINE)
        self.assertEqual(redactor.feed(b"\nnext\n") + redactor.close(), WITHHELD + b"\nnext\n")
        self.assertEqual((redactor.redacted, redactor.withheld), (0, 1))
        self.assertEqual(masked(b"y" * MAX_LINE), b"y" * MAX_LINE)
        self.assertEqual(masked(b"y" * (MAX_LINE + 1)), WITHHELD)

    def test_secrets_that_cannot_be_masked(self) -> None:
        for secret in ("", "\n", "short", "long-enough\nab"):
            self.refused("secret_too_short", Redactor, [secret])
        self.refused("secret_unusable", Redactor, ["redacted"])
        self.refused("secret_unusable", Redactor, ["line withheld"])

    def test_a_broken_stream_loses_its_last_line(self) -> None:
        def stream() -> Iterator[bytes]:
            yield b"one\ntwo " + SECRET[:9].encode()
            raise OSError("synthetic")

        out: list[bytes] = []
        with self.assertRaises(OSError):
            persist(stream(), [SECRET], out.append)
        self.assertEqual(out, [b"one\n"])


class Telemetry(ContractTest):
    def test_the_exit_code_survives(self) -> None:
        def fails(error: type[BaseException]) -> Any:
            def report(_: bytes) -> None:
                raise error
            return report

        # An error shown by the thread could repeat what the report held.
        shown = unittest.mock.patch.object(threading, "excepthook", lambda _: self.fail("shown"))
        noted = unittest.mock.patch("sys.stderr", new_callable=io.StringIO)
        began = time.monotonic()
        with shown, noted as text:
            self.assertEqual(finish(1, fails(KeyboardInterrupt)), (1, False))
        self.assertEqual(text.getvalue(), "")
        for code in (0, 1, 137):
            self.assertEqual(finish(code, lambda _: None), (code, True))
            for error in (OSError, SystemExit, KeyboardInterrupt, MemoryError):
                self.assertEqual(finish(code, fails(error)), (code, False))
        self.assertLess(time.monotonic() - began, 5)  # A failed report does not use up its time.

    def test_a_reporter_that_never_returns(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        self.assertEqual(finish(3, lambda _: release.wait() and None, seconds=0.05), (3, False))
        # It cannot keep the process alive either.
        self.assertTrue(all(item.daemon for item in threading.enumerate() if item is not threading.main_thread()))

    def test_no_thread(self) -> None:
        def refuse(*_: Any, **__: Any) -> None:
            raise RuntimeError("synthetic")

        with unittest.mock.patch.object(threading.Thread, "start", refuse):
            self.assertEqual(finish(4, lambda _: None), (4, False))

    def test_only_the_exit_code_is_reported(self) -> None:
        seen: list[bytes] = []
        finish(2, seen.append)
        self.assertEqual(seen, [b'{"exit_code":2}'])


class Meaning(ContractTest):
    GOOD = {"outcome": "failure", "tests": 3, "failures": 2, "failed": ["a", "b"]}

    def test_ids(self) -> None:
        one = {"file": "a.py", "suite": "S", "name": "n", "message": "x"}
        self.assertEqual(list(identify([one])), list(identify([{**one, "message": "y"}])))
        self.refused("duplicate_assertion", identify, [one, {**one, "message": "y"}])
        for change in ({"name": ""}, {"suite": None}, {"file": 1}):
            self.refused("assertion_unnamed", identify, [{**one, **change}])
        self.refused("assertion_unnamed", identify, [{"file": "a.py", "suite": "S"}])

    def test_results(self) -> None:
        match(self.GOOD, {**self.GOOD, "failed": ["b", "a"]})
        self.refused("fixture_mismatch", match, self.GOOD, {**self.GOOD, "tests": 4})
        self.refused("fixture_mismatch", match, self.GOOD, {**self.GOOD, "failed": ["a", "c"]})
        for change in ({"tests": 0, "failures": 0, "failed": [], "outcome": "success"}, {"tests": 1}, {"failures": 1}, {"outcome": "success"},
                       {"outcome": "failure", "failures": 0, "failed": []}, {"failed": ["a", "a"]}, {"failed": ["a", 1]}, {"failed": ["a", ""]},
                       {"failed": "ab"}, {"tests": "3"}, {"tests": True, "failures": 1, "failed": ["a"]}, {"failures": True, "failed": ["a"]},
                       {"skipped": 1}, {"failures": -1}):
            self.refused("contradictory_result", match, self.GOOD, {**self.GOOD, **change})
            self.refused("contradictory_fixture", match, {**self.GOOD, **change}, self.GOOD)


class Process(ContractTest):
    def test_one_artifact(self) -> None:
        record, stored = processed()
        self.assertEqual(stored, {"logs/build.txt": b"start\nkey [redacted] used\nend\n", "results.txt": b"3 passed\n"})
        rows = {item["path"]: item for item in record["payload"]["members"]}
        self.assertEqual({path: row["status"] for path, row in rows.items()},
                         {"image.bin": "WITHHELD", "logs/build.txt": "REDACTED", "results.txt": "KEPT"})
        for path, data in stored.items():
            self.assertEqual((rows[path]["digest"], rows[path]["bytes"]), (sha256(data), len(data)))
        self.assertIsNone(rows["image.bin"]["digest"])
        self.assertEqual(rows["logs/build.txt"]["lines_redacted"], 1)
        decision = record["envelope"]["decision"]
        self.assertEqual((decision["outcome"], decision["reasons"]), ("NO_DECISION", ["content_not_judged"]))
        self.assertIn("no_known_secrets", processed(secrets=[])[0]["envelope"]["decision"]["reasons"])

    def test_text_in_two_byte_characters_is_withheld(self) -> None:
        record, stored = processed({"a.txt": SECRET.encode("utf-16-le")})
        self.assertEqual((record["payload"]["members"][0]["status"], stored), ("WITHHELD", {}))

    def test_a_withheld_line_is_not_called_kept(self) -> None:
        row = processed({"a.txt": b"-----BEGIN X-----\n"})[0]["payload"]["members"][0]
        self.assertEqual((row["status"], row["lines_redacted"], row["lines_withheld"]), ("REDACTED", 0, 1))

    def test_which_artifact(self) -> None:
        data = packed(FILES)
        options: dict[str, Any] = {"at": AFTER, "secrets": [], "write": lambda *_: self.fail("written"), "enabled": True}
        self.refused("artifact_unknown", process, receipt(data), 8, data, **options)
        self.refused("digest_mismatch", process, receipt(data), 9, data + b"x", **options)
        self.refused("digest_unknown", process, receipt(data, digest=None), 9, data, **options)
        self.refused("artifact_expired", process, receipt(data), 9, data, **{**options, "at": LATER})
        self.refused("artifact_expired", process, receipt(data, expires_at=None), 9, data, **options)
        self.refused("unknown_kind", process, note(), 9, data, **options)
        self.refused("receipt_not_complete", process, receipt(data, expired=True), 9, data, **options)
        forged = receipt(data)  # Complete and expired at once, which the collector never writes.
        forged["payload"]["artifacts"][0]["expired"] = True
        self.refused("artifact_expired", process, reseal(forged), 9, data, **options)
        partial = receipt(data, missing="actions/runs/101/attempts/1/jobs")
        self.assertEqual(partial["payload"]["collection"]["state"], "INCOMPLETE")
        self.refused("receipt_not_complete", process, partial, 9, data, **options)

    def test_nothing_is_stored_when_one_member_is_refused(self) -> None:
        stored: dict[str, bytes] = {}
        for bad in (f"z-{SECRET}.txt", "z-ghp_" + "A" * 36):
            self.refused("secret_in_name", processed, {"a.txt": b"1", bad: b"2"}, write=stored.__setitem__)
        self.refused("nested_archive", processed, {"a.txt": b"1", "z.zip": b"2"}, write=stored.__setitem__)
        self.refused("expansion_exceeded", processed, max_bytes=8, write=stored.__setitem__)
        self.assertEqual(stored, {})


if __name__ == "__main__":
    unittest.main()
