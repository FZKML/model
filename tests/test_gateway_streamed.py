"""Recorded server-sent events exercise framing, identity, limits and terminal usage."""

import unittest
from unittest.mock import Mock

from fzkml_common import ContractError, canonical
from gateway.adapters import ADAPTERS, MAX_REPLY_BYTES
from gateway.provider import Identity
from gateway.streamed import MAX_EVENTS, read_stream

ADDRESS = "http://127.0.0.1:8000"
MODEL = "synthetic/stream"
IDENTITY = Identity("local", ADDRESS, "vllm", "synthetic", MODEL, None, None, None, 128)


def frame(delta=None, *, finish=None, model=MODEL):
    if delta is None:
        delta = {}
    return {"model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


USAGE = {"model": MODEL, "choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


def sse(*events):
    return b"".join(b"data: " + (item if isinstance(item, bytes) else canonical(item)) + b"\n\n" for item in events)


class RecordedStream(unittest.TestCase):
    def read(self, body, step=lambda: None, *, backend="vllm"):
        return read_stream(ADAPTERS[backend], body, IDENTITY, step)

    def test_fragments_produce_one_reply_with_terminal_usage(self):
        step = Mock()
        body = sse(frame({"content": "synthetic "}), frame({"content": "answer"}), frame(finish="stop"), USAGE, b"[DONE]")
        for backend in ("vllm", "llama_cpp"):
            with self.subTest(backend=backend):
                step.reset_mock()
                reply = self.read(body.replace(b"\n", b"\r\n"), step, backend=backend)
                self.assertEqual((reply.text, reply.input_tokens, reply.output_tokens), ("synthetic answer", 5, 2))
                self.assertEqual(step.call_count, 5)

    def test_termination_identity_and_usage_are_required(self):
        last = frame(finish="stop")
        for code, body in (
            ("identity_mismatch", sse(frame(model="synthetic/wrong"), last, USAGE, b"[DONE]")),
            ("malformed_reply", sse(last, USAGE)),
            ("malformed_reply", sse(last, b"[DONE]")),
            ("malformed_reply", sse(last, USAGE, USAGE, b"[DONE]")),
            ("malformed_reply", sse(last, frame({"content": "late"}), USAGE, b"[DONE]")),
            ("malformed_reply", sse(last, USAGE, b"[DONE]") + b"extra"),
            ("malformed_reply", sse(last, USAGE, b"[DONE]")[:-1]),
            ("malformed_reply", sse(last, {**USAGE, "usage": {"prompt_tokens": 5}}, b"[DONE]")),
            ("malformed_reply", b"event: completion\n" + sse(last, USAGE, b"[DONE]")),
            ("reply_too_large", b"x" * (MAX_REPLY_BYTES + 1)),
            ("reply_too_large", b":heartbeat\n" * MAX_EVENTS + sse(b"[DONE]")),
        ):
            with self.subTest(reason=code, bytes=len(body)), self.assertRaisesRegex(ContractError, code):
                self.read(body)

    def test_sparse_tool_indices_cannot_be_reordered_into_a_proposal(self):
        body = sse(frame({"tool_calls": [{"index": 2, "id": "t", "function": {"name": "exact_add"}}]}),
                   frame(finish="tool_calls"), USAGE, b"[DONE]")
        with self.assertRaisesRegex(ContractError, "malformed_reply"):
            self.read(body)
