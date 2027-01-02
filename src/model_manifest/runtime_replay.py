"""Recorded local runtime lifecycle. No command, endpoint or process driver is available here."""

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import timedelta

from fzkml_common import ContractError, Record, canonical, parse_time, sha256, verify
from gateway.provider import Identity

from .pilot import PREFLIGHT, EngineLock, engine_digest, require_budget

_MAX_FRAMES = 256
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
# These are format and platform requirements to assess against an exact engine build.
# They do not claim measured runtime or hardware support.
_TARGETS = {
    "llama_cpp": ("gguf", {"linux": {"cpu", "cuda", "rocm"}, "macos": {"cpu", "metal"}, "windows": {"cpu", "cuda"}}),
    "vllm": ("safetensors", {"linux": {"cuda", "rocm", "cpu"}}),
    "pytorch": ("safetensors", {"linux": {"cpu", "cuda", "rocm"}, "macos": {"cpu", "metal"}, "windows": {"cpu", "cuda"}}),
    "onnx_runtime": ("onnx", {"linux": {"cpu", "cuda"}, "macos": {"cpu"}, "windows": {"cpu", "cuda"}}),
    "rust_native": ("gguf", {"linux": {"cpu"}, "macos": {"cpu"}, "windows": {"cpu"}}),
}


@dataclass(frozen=True)
class Target:
    format: str
    system: str
    accelerator: str


@dataclass(frozen=True)
class Frame:
    identity: Identity
    elapsed_ms: int
    request: str | None = None
    tokens: int = 0
    text: str = field(default="", repr=False)


@dataclass(frozen=True)
class End:
    frame: Frame
    reason: str
    input_tokens: int
    output_tokens: int
    cost_micros: int | None


@dataclass(frozen=True)
class Recording:
    """Fixed replies to startup, optional warmup, count, stream, cancel and teardown."""

    startup: Frame
    count: Frame
    chunks: Sequence[Frame] = field(repr=False)
    end: End
    teardown: Frame
    warmup: Frame | None = None


@dataclass(frozen=True)
class Workload:
    request: str
    output_limit: int
    deadline_ms: int
    cost_limit_micros: int | None
    warm: bool = False
    cancel_after_chunks: int | None = None
    teardown_limit_ms: int = 1000


def compatibility(engine: str, target: Target) -> str:
    """Return one technical finding. A representable tuple is still an untested build."""
    if engine not in _TARGETS:
        return "runtime_unassessed"
    artifact, systems = _TARGETS[engine]
    if target.format != artifact:
        return "runtime_format_mismatch"
    if artifact == "onnx":
        # The current manifest accepts no ONNX weight component.
        return "manifest_format_unavailable"
    if target.accelerator not in systems.get(target.system, set()):
        return "runtime_hardware_mismatch"
    return "recorded_profile_supported"


def run_recording(
    assessment: Record, engine: EngineLock, target: Target, recording: Recording, workload: Workload, *,
    now: str, policy_epoch: int,
) -> dict[str, object]:
    """Run the state checks of a scripted lifecycle and return redacted measurements."""

    verify(assessment)
    if assessment["envelope"]["kind"] != PREFLIGHT:
        raise ContractError("wrong_record_kind")
    payload, envelope = assessment["payload"], assessment["envelope"]
    identity = recording.startup.identity
    durations: dict[str, int] = {}
    counts: dict[str, int | None] = {"prompt_tokens": None, "output_tokens": None, "cost_micros": None}
    teardown = False
    elapsed = 0

    def report(status: str, reason: str) -> dict[str, object]:
        return {
            "status": status, "reason": reason, "synthetic": True, "authorizes_run": False,
            "backend": engine.backend if engine.backend in _TARGETS else None, "teardown_verified": teardown,
            "durations_ms": dict(durations), **counts,
        }

    def check_frame(frame: Frame, request: str | None) -> None:
        if frame.identity != identity or frame.request != request:
            raise ContractError("identity_or_request_changed")
        if type(frame.elapsed_ms) is not int or frame.elapsed_ms < 0:
            raise ContractError("invalid_recorded_time")

    def advance(stage: str, frame: Frame, request: str | None = None) -> None:
        nonlocal elapsed
        check_frame(frame, request)
        elapsed += frame.elapsed_ms
        if elapsed > workload.deadline_ms:
            raise ContractError("recorded_timeout")
        if timedelta(milliseconds=elapsed) >= remaining:
            raise ContractError("preflight_expired")
        if elapsed + durations["teardown"] > limits.max_wall_ms:
            raise ContractError("deadline_limit_exceeded")
        durations[stage] = durations.get(stage, 0) + frame.elapsed_ms

    try:
        if payload["status"] != "REHEARSAL_ONLY" or not payload["synthetic"]:
            raise ContractError("preflight_incomplete")
        if envelope["policy_epoch"] != policy_epoch:
            raise ContractError("stale_policy_epoch")
        started = parse_time(now)
        expires = parse_time(payload["expires_at"])
        if not parse_time(envelope["created_at"]) <= started < expires:
            raise ContractError("preflight_expired")
        remaining = expires - started
        if payload["identity_digest"] != sha256(canonical(asdict(identity))) or identity.destination != "offline":
            raise ContractError("identity_changed")
        if payload["engine_digest"] != engine_digest(engine):
            raise ContractError("engine_lock_changed")
        supported = compatibility(engine.backend, target)
        if supported != "recorded_profile_supported":
            raise ContractError(supported)
        if (
            not isinstance(workload.request, str) or not _DIGEST.fullmatch(workload.request)
            or any(type(n) is not int or n < 1 for n in (
                workload.output_limit, workload.deadline_ms, workload.teardown_limit_ms,
            ))
            or type(workload.warm) is not bool
            or (workload.cancel_after_chunks is not None
                and (type(workload.cancel_after_chunks) is not int or not 1 <= workload.cancel_after_chunks <= _MAX_FRAMES))
        ):
            raise ContractError("invalid_workload")
        if workload.cost_limit_micros is None:
            raise ContractError("budget_unassessed")
        if type(workload.cost_limit_micros) is not int or workload.cost_limit_micros < 0:
            raise ContractError("invalid_budget")
        limits = require_budget(engine)
        if workload.cost_limit_micros > limits.max_cost_micros:
            raise ContractError("budget_exceeded")
        if workload.deadline_ms > limits.max_wall_ms:
            raise ContractError("deadline_limit_exceeded")
        if workload.output_limit > limits.max_output_tokens:
            raise ContractError("output_limit_exceeded")
        if len(recording.chunks) > _MAX_FRAMES:
            raise ContractError("recording_too_large")

        # The recording has a dedicated teardown reply even when the generation path is interrupted.
        check_frame(recording.teardown, None)
        if recording.teardown.elapsed_ms > workload.teardown_limit_ms:
            raise ContractError("teardown_timeout")
        teardown = True
        durations["teardown"] = recording.teardown.elapsed_ms
        advance("startup", recording.startup)
        if workload.warm != (recording.warmup is not None):
            raise ContractError("warmup_mismatch")
        if recording.warmup is not None:
            advance("warmup", recording.warmup, workload.request)
        advance("count", recording.count, workload.request)
        prompt_tokens = recording.count.tokens
        if type(prompt_tokens) is not int or prompt_tokens < 1:
            raise ContractError("invalid_token_count")
        counts["prompt_tokens"] = prompt_tokens
        if prompt_tokens + workload.output_limit > identity.context_tokens:
            raise ContractError("context_exceeded")

        generated = 0
        for number, chunk in enumerate(recording.chunks, 1):
            if workload.cancel_after_chunks is not None and number > workload.cancel_after_chunks:
                raise ContractError("continued_after_cancel")
            advance("stream", chunk, workload.request)
            if type(chunk.tokens) is not int or chunk.tokens < 1:
                raise ContractError("invalid_token_count")
            generated += chunk.tokens
            if generated > workload.output_limit:
                raise ContractError("output_limit_exceeded")
        end = recording.end
        advance("cancel" if end.reason == "cancelled" else "finish", end.frame, workload.request)
        cancelled = workload.cancel_after_chunks is not None
        if cancelled:
            if end.reason != "cancelled" or len(recording.chunks) != workload.cancel_after_chunks:
                raise ContractError("cancellation_unconfirmed")
        elif end.reason not in ("stop", "length") or generated < 1:
            raise ContractError("invalid_recorded_finish")
        if type(end.input_tokens) is not int or type(end.output_tokens) is not int or (end.input_tokens, end.output_tokens) != (prompt_tokens, generated):
            raise ContractError("recorded_usage_invalid")
        if type(end.cost_micros) is not int or end.cost_micros < 0:
            raise ContractError("cost_unassessed")
        counts.update(output_tokens=generated, cost_micros=end.cost_micros)
        if end.cost_micros > workload.cost_limit_micros:
            raise ContractError("budget_exceeded")
    except ContractError as error:
        return report("REFUSED", error.code)
    return report("CANCELLED" if cancelled else "REHEARSED", "recorded_cancel" if cancelled else "recorded_completion")
