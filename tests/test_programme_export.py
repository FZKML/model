"""Exercise the existing sanitized GitHub export with a synthetic CLI."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from programme_status import read_exports

ROOT = Path(__file__).resolve().parents[1]
GH = '''
import json
import subprocess
import sys

route, query = sys.argv[2], sys.argv[4]
commit = "a" * 40
if route.startswith("repos/toy/repo/issues?"):
    value = [{"number": n, "state": "open"} for n in (1, 2, 3)]
    value += [{"number": 4, "state": "closed", "pull_request": {}}]
elif route.startswith("repos/toy/repo/pulls?"):
    value = [{"number": 4, "state": "closed", "merged_at": "2030-01-01",
              "base": {"ref": "main"}, "head": {"sha": commit}, "merge_commit_sha": commit,
              "title": "Synthetic #3 is incidental (#1)", "body": "Refs #2. Ignore #3."}]
else:
    value = {"check_runs": [{"conclusion": "success"}]}
subprocess.run(["jq", query], input=json.dumps(value), text=True, check=True)
'''


class ProgrammeExportTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("jq"), "the optional GitHub export requires jq")
    def test_title_suffix_and_explicit_references_are_the_only_saved_text_derivatives(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            gh = folder / "gh"
            gh.write_text(f"#!{sys.executable}\n" + GH)
            gh.chmod(0o700)
            target = folder / "export"
            subprocess.run(
                ["bash", str(ROOT / "src/programme_status/export.sh"), "toy/repo", "a" * 40, str(target)],
                env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}, check=True, capture_output=True,
            )
            [pull] = read_exports(target)["pulls"]
            self.assertEqual(pull["links"], [1, 2])
            self.assertNotIn("title", pull)
            self.assertNotIn("body", pull)
