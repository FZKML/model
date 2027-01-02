"""Check the operator command against the real gateway and its synthetic authority."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from gateway.__main__ import main


class Operator(unittest.TestCase):
    def invoke(self, *args):
        output, error = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["gateway", "local-rehearsal", *args]), redirect_stdout(output), redirect_stderr(error):
            code = main()
        return code, output.getvalue(), error.getvalue()

    def test_explicit_opt_in_is_required(self):
        code, output, error = self.invoke()
        self.assertEqual((code, output, error.strip()), (2, "", "refused: execution_disabled"))

    def test_two_recorded_wire_formats_use_the_existing_gateway(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")) as network:
            for backend in ("vllm", "llama_cpp"):
                with self.subTest(backend=backend):
                    flags = ("--enable-synthetic", "--backend", backend)
                    code, output, error = self.invoke(*flags)
                    self.assertEqual((code, error), (0, ""))
                    self.assertEqual(self.invoke(*flags), (code, output, error))
                    value = json.loads(output)
                    self.assertEqual((value["state"], value["reason"], value["backend"]),
                                     ("COMPLETED", "reply_accepted", backend))
                    self.assertEqual(value["requests_sent"], 2)
                    self.assertEqual(value["usage"]["input_tokens"], 3)
                    self.assertEqual(value["usage"]["output_tokens"], 2)
                    self.assertEqual(value["independent_acceptance"], "NOT_OBTAINED")
                    self.assertFalse(value["authorizes_run"])
                    self.assertNotIn("Synthetic completion", output)
                    self.assertNotIn("Synthetic operator rehearsal", output)
        network.assert_not_called()
