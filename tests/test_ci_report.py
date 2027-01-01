"""A report shows every attempt and can be made again from its recording (#26)."""

import contextlib
import io
import json
import tempfile
import unittest
import unittest.mock
from base64 import b64decode, b64encode
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ci_collector import Response
from fzkml_common import canonical
from gen.ci_event import CPU
from gen.ci_receipt import AFTER, World
from gen.ci_report import reports, retried
from support import ContractTest

NAME = "FZKML/fzkml"
_line, main, replay, report, save = reports._line, reports.main, reports.replay, reports.report, reports.save


class Two:
    """Two runs. The second does not exist."""

    def __init__(self) -> None:
        self.world = retried()

    def get(self, path: str, params: Mapping[str, str]) -> Response:
        return self.world.get(path, params)


class Report(ContractTest):
    def test_a_green_retry_keeps_its_failure(self) -> None:
        _, found = save(retried(), NAME, [101], at=AFTER)
        first, second = found["payload"]["runs"][0]["attempts"]
        self.assertEqual((first["conclusion"], first["outcome"]), ("failure", "FAIL"))
        self.assertEqual((second["conclusion"], second["outcome"]), ("success", "NO_DECISION"))
        self.assertIn("earlier_attempt_failed", second["reasons"])
        receipts = {item["digest"] for item in found["envelope"]["inputs"]}
        self.assertEqual(receipts, {first["receipt"], second["receipt"]})
        self.assertEqual(found["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_a_refused_run_is_listed(self) -> None:
        _, found = save(Two(), NAME, [999, 101], at=AFTER)
        self.assertEqual([(row["run"], row["refused"], len(row["attempts"])) for row in found["payload"]["runs"]],
                         [(999, "run_unavailable", 0), (101, None, 2)])
        self.assertIn("runs_refused", found["envelope"]["decision"]["reasons"])

    def test_requests(self) -> None:
        self.refused("no_runs", report, retried(), NAME, [], at=AFTER)
        self.refused("duplicate_run", report, retried(), NAME, [101, 101], at=AFTER)
        self.refused("malformed_timestamp", report, retried(), NAME, [101], at="today")


class Recording(ContractTest):
    def setUp(self) -> None:
        self.data, self.found = save(Two(), NAME, [101, 999], at=AFTER)

    def test_replay_gives_the_same_bytes(self) -> None:
        self.assertEqual(canonical(replay(self.data)), canonical(self.found))
        self.assertEqual(save(Two(), NAME, [101, 999], at=AFTER)[0], self.data)

    def test_a_changed_recording(self) -> None:
        lines = self.data.splitlines(keepends=True)
        for data in (b"".join(lines[:-1]), b"".join(lines[:1]), self.data + lines[-1], b"".join([lines[0], *lines[2:]]),
                     b"".join([lines[0], lines[2], lines[1], *lines[3:]])):
            self.refused("not_recorded", replay, data)
        about = json.loads(lines[0])
        for head in ({**about, "recording": "other"}, {**about, "runs": 1}, {"at": AFTER}, [], 1):
            self.refused("malformed_recording", replay, b"".join([_line(head), *lines[1:]]))
        for data in (b"", b"\xff", b"{", b" " + self.data, self.data[:-1], self.data.replace(b":", b": ", 1), b"[" * 100_000):
            self.refused("malformed_recording", replay, data)
        first = json.loads(lines[1])
        for answer in ({**first, "status": True}, {**first, "more": 1}):
            self.refused("malformed_recording", replay, b"".join([lines[0], _line(answer), *lines[2:]]))
        # Where the question belongs, but no longer an object.
        self.refused("malformed_recording", replay, b"".join([lines[0], _line([1]), *lines[2:]]))
        altered = self.data.replace(b'"conclusion":"failure"', b'"conclusion":"success"')
        self.assertNotEqual(replay(altered)["envelope"]["digest"], self.found["envelope"]["digest"])

    def test_only_the_recorded_question_is_answered(self) -> None:
        first = json.loads(self.data.splitlines()[1])
        self.assertEqual(reports.Replay(self.data).get(first["path"], first["params"]).status, first["status"])
        self.refused("not_recorded", reports.Replay(self.data).get, first["path"] + "x", first["params"])
        self.refused("not_recorded", reports.Replay(self.data).get, first["path"], {"page": "2"})

    def test_a_recording_has_a_size_limit(self) -> None:
        with unittest.mock.patch("ci_collector.report.MAX_RECORDING", len(self.data) - 1):
            self.refused("too_large", replay, self.data)
        with unittest.mock.patch("ci_collector.report.MAX_RECORDING", len(self.data)):
            replay(self.data)

    def test_people_are_not_recorded(self) -> None:
        class Talkative(World):
            def run(self, number: int) -> dict[str, Any]:
                person = {"login": "synthetic-person", "email": "synthetic@example.invalid", "name": "synthetic-person", "id": 5, "type": "User"}
                return {**super().run(number), "actor": person, "triggering_actor": person, "display_title": "synthetic-person said",
                        "head_commit": {**super().run(number)["head_commit"], "author": person, "message": "synthetic-person"},
                        "repository": {**super().run(number)["repository"], "owner": person}, "head_repository": {"owner": person}}

            def check(self, *arguments: Any, **options: Any) -> dict[str, Any]:
                return {**super().check(*arguments, **options), "output": {"text": "synthetic-person"}}

        data, found = save(Talkative(CPU), NAME, [101], at=AFTER)
        self.assertNotIn(b"synthetic-person", data)
        self.assertNotIn(b"example.invalid", data)
        self.assertEqual(found["envelope"]["digest"], save(World(CPU), NAME, [101], at=AFTER)[1]["envelope"]["digest"])

    def test_recording_does_not_change_the_result(self) -> None:
        for world in (retried(), World(CPU), World(CPU, "pull_request")):
            world.artifacts = [{"id": 1, "name": "out", "digest": None, "size_in_bytes": 1, "expired": False, "expires_at": None}]
            self.assertEqual(report(world, NAME, [101], at=AFTER), save(world, NAME, [101], at=AFTER)[1])

    def test_only_the_toolchain_channel_is_kept_from_repository_file_contents(self) -> None:
        marker = b"synthetic_secret=marker"

        class FileBodies(World):
            def get(self, path, params):
                answer = super().get(path, params)
                if path.endswith("/jobs") and answer.status == 200:
                    jobs = [{**job, "content": b64encode(marker).decode()} for job in answer.body["jobs"]]
                    return Response(200, {**answer.body, "jobs": jobs})
                if "/contents/" not in path or answer.status != 200:
                    return answer
                content = b'channel = "1.85.1"\n' + marker if path.endswith("rust-toolchain.toml") else marker
                return Response(200, {**answer.body, "content": b64encode(content).decode()})

        data, found = save(FileBodies(CPU), NAME, [101], at=AFTER)
        self.assertEqual(found, report(FileBodies(CPU), NAME, [101], at=AFTER))
        self.assertEqual(found, replay(data))
        self.assertNotIn(b64encode(marker), data)
        responses = [json.loads(line) for line in data.splitlines()[1:]]
        contents = [b64decode(row["body"]["content"]) for row in responses
                    if isinstance(row["body"], dict) and "content" in row["body"]]
        self.assertEqual(contents, [b'channel = "1.85.1"\n'])

    def test_a_secret_stops_the_recording(self) -> None:
        world = World(CPU)
        world.artifacts = [{"id": 1, "name": "ghp_" + "A" * 36, "digest": None, "size_in_bytes": 1, "expired": False, "expires_at": None}]
        _, found = save(world, NAME, [101], at=AFTER)
        self.assertEqual(found["payload"]["runs"][0]["refused"], "secret_marker")
        self.assertNotIn(b"ghp_", save(world, NAME, [101], at=AFTER)[0])


class CommandLine(ContractTest):
    def run_main(self, *arguments: str) -> tuple[int, str]:
        with contextlib.redirect_stdout(io.StringIO()) as text:
            return main(list(arguments)), text.getvalue()

    def test_save_then_replay(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "one.jsonl"))
            with unittest.mock.patch("ci_collector.report.HttpsTransport", lambda _: Two()):
                status, saved = self.run_main("save", path, NAME, "101", "999")
                self.assertEqual(status, 0)
                with self.assertRaises(FileExistsError):
                    self.run_main("save", path, NAME, "101")
            with unittest.mock.patch("ci_collector.report.HttpsTransport", lambda _: self.fail("used the network")):
                self.assertEqual(self.run_main("replay", path), (0, saved))
            self.assertIn("999: refused, run_unavailable", saved)
            self.assertIn("101 attempt 1: push, failure", saved)
        self.assertEqual(self.run_main("replay")[0], 2)
        self.assertEqual(self.run_main("save", "x", NAME)[0], 2)


if __name__ == "__main__":
    unittest.main()
