"""Rehearse disabled local serving and closed tool proposals with recorded responses."""

import threading
import unittest
from dataclasses import replace

from fzkml_common import ContractError, canonical, seal
from gateway import Message
from gateway.adapters import HttpResponse
from gateway.local_serving import LOCAL_SESSION, LocalObservation, LocalServing, identity_digest, tool_profiles
from gateway.offline import ScriptedTransport
from gateway_support import PUBLIC, SECRET, GatewayWorld, verify_model_once
from support import digest
from test_gateway_offline import ADDRESS, answer, call
from test_gateway_streamed import USAGE, frame, sse
from trust_support import LATER, T0, T1, T2

MESSAGES = (Message("user", SECRET, PUBLIC),)
OBSERVED = LocalObservation(digest("a"), digest("b"), digest("c"), 4096, 1024)
COUNT = HttpResponse(200, ADDRESS, b'{"count": 5}')


class LocalServingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = GatewayWorld()
        self.addCleanup(self.world.close)
        verify_model_once(self.world)
        self.world.identity = replace(self.world.identity, backend="vllm", destination=ADDRESS)

    def documents(self, tools=(), *, profile_changes=None, messages=MESSAGES):
        chosen = set(tools)
        profile = self.world.profile(**{
            "tools": [row for row in tool_profiles() if row["name"] in chosen], **(profile_changes or {}),
        })
        request = self.world.ask_model(profile, messages, tools=sorted(chosen))
        return request, profile, self.world.permit(request)

    def binding(self, documents, *, epoch=0, outcome="NO_DECISION", **changes):
        request, profile, decision = documents
        return seal(
            kind=LOCAL_SESSION, subject_id="synthetic:serving:1", purpose="synthetic_test",
            actor={"id": "producer:serving", "role": "producer"},
            created_at=T0, policy_epoch=epoch, outcome=outcome, payload={
                "schema_version": "1.0.0", "synthetic": True, "authorizes_run": False,
                "profile": profile["record"]["envelope"]["digest"],
                "request": request["envelope"]["digest"], "decision": decision["envelope"]["digest"],
                "identity": identity_digest(self.world.identity),
                "host": OBSERVED.host, "runtime": OBSERVED.runtime, "artifact": OBSERVED.artifact,
                "memory_limit_bytes": 2048, "expires_at": LATER, **changes,
            },
        )

    def provider(self, binding, script=(COUNT,), **changes):
        return LocalServing(binding, **{
            "identity": self.world.identity, "observation": OBSERVED, "transport": ScriptedTransport(script),
            "enable_synthetic": True, **changes,
        })

    def infer(self, documents, provider, *, messages=MESSAGES, offline=True):
        request, profile, decision = documents
        return self.world.gateway(provider=provider, offline=offline).infer(
            request, messages, profile=profile, decision=decision, model=self.world.proof,
        )

    def test_one_session_accepts_typed_proposals_from_all_domains_once(self) -> None:
        names = [row["name"] for row in tool_profiles()]
        documents = self.documents(names)
        binding = self.binding(documents)
        arguments = {
            "exact_add": '{"left":2,"right":3}',
            "inspect_rust_os_source": '{"source_digest":"' + digest("d") + '"}',
        }
        calls = [
            call(name, arguments.get(name, '{"record_digest":"' + digest("d") + '"}'), id=f"synthetic-{index}")
            for index, name in enumerate(names)
        ]
        provider = self.provider(binding, [COUNT, answer("synthetic suggestions", finish="tool_calls", tools=calls)])
        result = self.infer(documents, provider)
        self.assertEqual(result.state, "COMPLETED")
        self.assertEqual([item.name for item in result.tools], names)
        self.assertEqual(len(provider.transport.sent), 2)
        self.assertEqual(result.attempt["payload"]["usage"]["input_tokens"], 5)
        self.assertIn(binding["envelope"]["digest"], [item["digest"] for item in result.record["envelope"]["inputs"]])
        self.assertNotIn(SECRET.encode(), canonical(result.record) + canonical(result.attempt))
        self.assertEqual(self.infer(documents, provider).reason, "capability_replayed")
        self.assertEqual(len(provider.transport.sent), 2)

    def test_rejects_bad_startup_identity_and_authority(self) -> None:
        documents = self.documents()
        binding, identity = self.binding(documents), self.world.identity
        cases = (
            ("execution_disabled", binding, {"enable_synthetic": False}),
            ("execution_disabled", binding, {"enable_synthetic": 1}),
            ("execution_disabled", self.binding(documents, outcome="ALLOW"), {}),
            ("identity_mismatch", binding, {"identity": replace(identity, route="hosted")}),
            ("identity_mismatch", binding, {"identity": replace(identity, backend="mlx_lm")}),
            ("identity_mismatch", binding, {"identity": replace(identity, served_name="/unapproved/model")}),
            ("identity_mismatch", binding, {"identity": replace(identity, served_name="synthetic/other")}),
            ("identity_mismatch", binding, {"identity": replace(identity, backend_version="2.0.0")}),
            ("identity_mismatch", binding, {"identity": replace(identity, build_digest=digest("1"))}),
            ("identity_mismatch", binding, {"identity": replace(identity, tokenizer_digest=digest("1"))}),
            ("identity_mismatch", binding, {"identity": replace(identity, template_digest=digest("1"))}),
            ("identity_mismatch", binding, {"identity": replace(identity, context_tokens=32)}),
            ("unexpected_destination", binding, {"identity": replace(identity, destination="https://outside.invalid:80")}),
            ("unexpected_destination", binding, {"identity": replace(identity, destination="http://127.0.0.1:8080/model")}),
            ("unexpected_destination", binding, {"identity": replace(identity, destination="http://127.0.0.1:99999")}),
            ("identity_mismatch", binding, {"observation": replace(OBSERVED, host=digest("1"))}),
            ("identity_mismatch", binding, {"observation": replace(OBSERVED, runtime=digest("1"))}),
            ("identity_mismatch", binding, {"observation": replace(OBSERVED, artifact=digest("1"))}),
            ("capacity_unassessed", binding, {"observation": replace(OBSERVED, available_bytes=None)}),
            ("capacity_unassessed", binding, {"observation": replace(OBSERVED, required_bytes=True)}),
            ("capacity_exceeded", binding, {"observation": replace(OBSERVED, available_bytes=1023)}),
            ("capacity_exceeded", self.binding(documents, memory_limit_bytes=1023), {}),
            ("execution_disabled", binding, {"transport": object()}),
            ("network_disabled", binding, {"transport": ScriptedTransport([lambda _: COUNT])}),
        )
        for expected, stated, options in cases:
            with self.subTest(expected=expected, options=options), self.assertRaisesRegex(ContractError, expected):
                self.provider(stated, **options)

    def test_exact_session_permissions_are_checked_before_counting(self) -> None:
        documents = self.documents()
        variants = (
            ("resource_mismatch", {"request": digest("1")}),
            ("resource_mismatch", {"decision": digest("1")}),
            ("resource_mismatch", {"profile": digest("1")}),
            ("stale_policy_epoch", {"epoch": 1}),
            ("time_exceeded", {"expires_at": T1}),
        )
        for expected, changes in variants:
            with self.subTest(expected=expected, changes=changes):
                provider = self.provider(self.binding(documents, **changes))
                self.assertEqual(self.infer(documents, provider).reason, expected)
                self.assertEqual(provider.transport.sent, [])
        provider = self.provider(self.binding(documents))
        self.assertEqual(self.infer(documents, provider, offline=False).reason, "execution_disabled")
        self.assertEqual(provider.transport.sent, [])
        self.world.store.revoke(OBSERVED.artifact)
        self.assertEqual(self.infer(documents, provider).reason, "revoked")
        self.assertEqual(provider.transport.sent, [])

    def test_expired_lease_refuses_before_prompt_is_counted(self) -> None:
        documents = self.documents()
        request, profile, _ = documents
        lease = self.world.broker.require_live(documents[2]["payload"]["lease"], self.world.now)
        self.world.now = lease["expires_at"]
        provider = self.provider(self.binding(documents))
        self.assertEqual(self.infer((request, profile, documents[2]), provider).reason, "lease_expired")
        self.assertEqual(provider.transport.sent, [])

    def test_expiry_after_counting_cancels_without_generation(self) -> None:
        documents = self.documents()
        provider = self.provider(self.binding(documents, expires_at=T2), [COUNT, answer()])
        gateway = self.world.gateway(provider=provider)
        count = gateway._count

        def finish_count(*args):
            counted = count(*args)
            self.world.now = T2
            return counted

        gateway._count = finish_count
        request, profile, decision = documents
        result = gateway.infer(request, MESSAGES, profile=profile, decision=decision, model=self.world.proof)
        self.assertEqual((result.reason, result.state), ("time_exceeded", "CANCELLED"))
        self.assertEqual(len(provider.transport.sent), 1)
        self.assertEqual(result.attempt["payload"]["generation"], "none")

    def test_tool_proposals_with_malformed_arguments_and_unknown_usage(self) -> None:
        cases = (
            ("invalid_tool_arguments", answer(finish="tool_calls", tools=[call("exact_add", '{"left":true,"right":3}')])),
            ("unexpected_tool", answer(finish="tool_calls", tools=[call("console")])),
            ("provider_failed", answer(status=500)),
        )
        for expected, response in cases:
            with self.subTest(expected=expected):
                # Each trial has a new explicit request and a new authorization.
                documents = self.documents(["exact_add"])
                provider = self.provider(self.binding(documents), [COUNT, response])
                result = self.infer(documents, provider)
                self.assertEqual((result.reason, result.tools, result.text), (expected, (), None))
                if expected == "provider_failed":
                    self.assertIsNone(result.attempt["payload"]["usage"])

    def test_signed_profile_cannot_widen_tool_catalog_or_replace_transport(self) -> None:
        tool = {"name": "unregistered", "arguments": []}
        documents = self.documents(profile_changes={"tools": [tool]})
        provider = self.provider(self.binding(documents))
        self.assertEqual(self.infer(documents, provider).reason, "tool_not_allowed")
        self.assertEqual(provider.transport.sent, [])

        documents = self.documents()
        provider = self.provider(self.binding(documents))
        provider.transport = ScriptedTransport([COUNT, answer()])
        self.assertEqual(self.infer(documents, provider).reason, "network_disabled")
        self.assertEqual(provider.transport.sent, [])

    def test_streamed_tool_proposal_uses_the_existing_gateway_checks(self) -> None:
        documents = self.documents(["exact_add"])
        model = self.world.identity.served_name
        body = sse(
            frame({"tool_calls": [{"index": 0, "id": "call", "function": {
                "name": "exact_add", "arguments": '{"left":2,',
            }}]}, model=model),
            frame({"tool_calls": [{"index": 0, "function": {"arguments": '"right":3}'}}]}, model=model),
            frame(finish="tool_calls", model=model), {**USAGE, "model": model}, b"[DONE]",
        )
        provider = self.provider(self.binding(documents), [COUNT, HttpResponse(200, ADDRESS, body)], streaming=True)
        result = self.infer(documents, provider)
        self.assertEqual(result.state, "COMPLETED")
        self.assertEqual(result.tools[0].arguments, {"left": 2, "right": 3})
        self.assertEqual(result.attempt["payload"]["usage"]["output_tokens"], 2)
        sent = provider.transport.sent[1].body
        self.assertIn(b'"stream": true', sent)
        self.assertIn(b'"include_usage": true', sent)

    def test_revocation_between_stream_frames_discards_partial_output(self) -> None:
        from unittest.mock import patch

        from gateway.local_serving import read_stream

        documents = self.documents()
        model = self.world.identity.served_name
        body = sse(
            frame({"content": SECRET}, model=model), frame({"content": " tail"}, model=model),
            frame(finish="stop", model=model), {**USAGE, "model": model}, b"[DONE]",
        )
        provider = self.provider(self.binding(documents), [COUNT, HttpResponse(200, ADDRESS, body)], streaming=True)
        gateway = self.world.gateway(provider=provider)
        received = threading.Event()

        def watched(adapter, wire, identity, step):
            frames = 0

            def boundary():
                nonlocal frames
                frames += 1
                if frames == 2:
                    received.set()
                step()

            return read_stream(adapter, wire, identity, boundary)

        def clock():
            if received.is_set():
                self.world.store.revoke(OBSERVED.artifact)
                received.clear()
            return self.world.now

        gateway.clock = clock
        request, profile, decision = documents
        with patch("gateway.local_serving.read_stream", side_effect=watched):
            result = gateway.infer(request, MESSAGES, profile=profile, decision=decision, model=self.world.proof)
        self.assertEqual((result.reason, result.state, result.text), ("revoked", "CANCELLED", None))
        self.assertEqual(result.tools, ())
        self.assertIsNone(result.attempt["payload"]["usage"])
        self.assertNotIn(SECRET.encode(), canonical(result.record) + canonical(result.attempt))

    def test_evidence_reference_cannot_be_a_path(self) -> None:
        documents = self.documents(["inspect_rust_os_source"])
        proposal = call("inspect_rust_os_source", '{"source_digest":"synthetic/file"}')
        provider = self.provider(self.binding(documents), [COUNT, answer(finish="tool_calls", tools=[proposal])])
        result = self.infer(documents, provider)
        self.assertEqual((result.reason, result.tools), ("invalid_tool_arguments", ()))
