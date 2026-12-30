"""Which contexts and how many sequences a build would fit on a host, by calculation (#161).

An estimate never authorizes a run. A value that nobody knows leaves the build unassessed, and is not guessed.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify

HOST, LAYOUT, CAPACITY = "metrics.host", "metrics.layout", "metrics.capacity"
CONTEXTS, SEQUENCES, BATCHES = (2048, 8192, 32768), (1, 2, 4, 8), (512, 2048)


@dataclass(frozen=True)
class Need:
    """Bytes in each memory. On a unified host both lie in the same memory."""

    ram: int = 0
    accelerator: int = 0

    def __add__(self, other: "Need") -> "Need":
        return Need(self.ram + other.ram, self.accelerator + other.accelerator)


@dataclass(frozen=True)
class TokenBudget:
    prompt: int
    output: int


@dataclass(frozen=True)
class WorkloadLimits:
    batch_tokens: int
    running: int
    waiting: int


@dataclass(frozen=True)
class Throughput:
    """Measured whole-batch lower bounds on the exact host and layout, in tokens per second."""

    host_digest: str
    layout_digest: str
    batch_tokens: int
    running: int
    prompt_per_second: int
    output_per_second: int
    observed_at: str
    expires_at: str


def describe(kind: str, name: str, payload: dict[str, Any], *, created_at: str, policy_epoch: int) -> Record:
    """Seal a host or a layout. Contradictory cells are refused, so that a gap is never read as zero."""
    if kind not in (HOST, LAYOUT):
        raise ContractError("unknown_kind")
    record = _seal(kind, name, payload, created_at, policy_epoch, [], "recorded")
    _check(record)
    return record


def _seal(
    kind: str, name: str, payload: dict[str, Any], created_at: str, policy_epoch: int, inputs: list[dict[str, str]], reason: str,
) -> Record:
    return seal(
        kind=kind, subject_id=f"{kind.replace('.', ':')}:{name}", payload={"schema_version": "1.0.0", **payload}, purpose="evidence",
        actor={"id": "producer:capacity", "role": "producer"}, policy_epoch=policy_epoch, created_at=created_at, inputs=inputs,
        outcome="NO_DECISION", reasons=[reason], invalidated_by=["build_changed", "host_changed", "runtime_changed"],
    )


def _cells(value: Any, path: str = "") -> Iterator[tuple[str, Mapping[str, Any]]]:
    if isinstance(value, dict):
        if set(value) == {"value", "basis"}:
            yield path, value
        else:
            for name, item in value.items():
                yield from _cells(item, f"{path}/{name}" if path else name)
    elif isinstance(value, list):
        for at, item in enumerate(value):
            yield from _cells(item, f"{path}/{at}")


def _check(record: Record) -> None:
    verify(record)
    for _, cell in _cells(record["payload"]):
        if (cell["value"] is None) != (cell["basis"] == "missing"):
            raise ContractError("contradictory_cell")
    if record["envelope"]["kind"] == LAYOUT and record["payload"]["placement"] == "ram" and record["payload"]["mapped_bytes"]["value"]:
        raise ContractError("contradictory_layout")


def _unknown(payload: Mapping[str, Any]) -> list[str]:
    """Every field that has to be known and is not, by its path."""
    found = [path for path, cell in _cells(dict(payload)) if cell["value"] is None]
    found += [name for name in ("build", "runtime", "precision", "placement", "context_tokens", "cache") if name in payload and payload[name] is None]
    for at, group in enumerate((payload.get("cache") or {}).get("groups", ())):
        found += [f"cache/groups/{at}/{name}" for name in ("layers", "kv_heads", "head_dim") if name in group and group[name] is None]
        if group.get("window_known") is False:
            found.append(f"cache/groups/{at}/window")
    return sorted(set(found))


def _assumed(payload: Mapping[str, Any]) -> list[str]:
    return [path for path, cell in _cells(dict(payload)) if cell["basis"] in ("stated", "estimated")]


def cache_bytes(cache: Mapping[str, Any], tokens: int) -> int:
    """The cache of one sequence that may grow to ``tokens``, prompt and answer together. Whole blocks are held."""
    if type(tokens) is not int or tokens < 1:
        raise ContractError("invalid_tokens")
    step, row = cache["block_tokens"], cache["row_block"]
    total = 0
    for group in cache["groups"]:
        if group["kind"] == "state":
            total += group["layers"] * group["bytes_per_sequence"]["value"]
            continue
        held = tokens if group["window"] is None else min(tokens, group["window"])
        rows = -(-held // step) * step
        # Keys and values, each one row for a token in every layer.
        total += 2 * group["layers"] * rows * -(-group["kv_heads"] * group["head_dim"] // row["elements"]) * row["bytes"]
    return total


def request_bytes(layout: Record, prompt_tokens: int, most_output_tokens: int) -> int:
    """What must be reserved for one request before it starts, so that its longest answer still fits."""
    _check(layout)
    if layout["envelope"]["kind"] != LAYOUT:
        raise ContractError("unknown_kind")
    said = layout["payload"]
    if _unknown(said):
        raise ContractError("layout_unknown")
    if any(type(tokens) is not int for tokens in (prompt_tokens, most_output_tokens)):
        raise ContractError("invalid_tokens")
    if min(prompt_tokens, most_output_tokens) < 1 or prompt_tokens + most_output_tokens > said["context_tokens"]:
        raise ContractError("context_exceeded")
    return cache_bytes(said["cache"], prompt_tokens + most_output_tokens)


def usable(host: Mapping[str, Any]) -> Need:
    """Memory that may be planned: headroom off first, rounded down, then the reserve. Never below zero."""
    keep = 100 - host["headroom_percent"]
    return Need(*(
        max(host[name]["value"] * keep // 100 - host["reserved"][name]["value"], 0) for name in ("ram_bytes", "accelerator_bytes")
    ))


def fixed_bytes(layout: Mapping[str, Any], batch_tokens: int, unified: bool) -> Need:
    """What a loaded build needs before the first sequence."""
    work = layout["weights_bytes"]["value"] + layout["activation_bytes_per_token"]["value"] * batch_tokens
    main = Need(accelerator=work) if layout["placement"] == "accelerator" else Need(ram=work)
    # On a unified host the mapped weights are the pages that the accelerator reads. They count once.
    mapped = Need(ram=0 if unified else layout["mapped_bytes"]["value"])
    return main + mapped + sum((
        Need(layout[name]["ram_bytes"]["value"], layout[name]["accelerator_bytes"]["value"]) for name in ("runtime_bytes", "temporary_bytes")
    ), Need())


def _over(need: Need, room: Need, unified: bool) -> list[tuple[str, int]]:
    """Each memory with the bytes that are left in it, negative if it is too small."""
    left = [("accelerator", room.accelerator - need.accelerator)]
    return [*left, ("unified", room.ram - need.ram - need.accelerator) if unified else ("ram", room.ram - need.ram)]


def _place(layout: Mapping[str, Any], amount: int) -> Need:
    return Need(accelerator=amount) if layout["placement"] == "accelerator" else Need(ram=amount)


def _combine(layout: Mapping[str, Any], room: Need, unified: bool, context: int, sequences: int, batch: int) -> dict[str, Any]:
    need = fixed_bytes(layout, batch, unified) + _place(layout, sequences * cache_bytes(layout["cache"], context))
    left = _over(need, room, unified)
    tightest, spare = min(left, key=lambda item: item[1])
    limit = None
    if context > layout["context_tokens"]:
        limit = "context"
    elif batch < sequences:
        limit = "batch"  # Every running sequence adds a token to each step.
    elif spare < 0:
        limit = tightest
    return {
        "context_tokens": context, "sequences": sequences, "batch_tokens": batch, "ram_bytes": need.ram, "accelerator_bytes": need.accelerator,
        "feasible": limit is None, "limited_by": limit, "short_bytes": max(-spare, 0), "spare_bytes": max(spare, 0),
    }


def _most(layout: Mapping[str, Any], room: Need, unified: bool, context: int, batch: int) -> int:
    """The highest number of sequences that fits, not only among those of the sweep."""
    if context > layout["context_tokens"]:
        return 0
    main = "accelerator" if layout["placement"] == "accelerator" else "ram"
    left = dict(_over(fixed_bytes(layout, batch, unified), room, unified))
    if min(left.values()) < 0:
        return 0
    held = min(left[name] for name in left if name in (main, "unified"))
    return min(held // cache_bytes(layout["cache"], context), batch)


def plan_capacity(
    host: Record, layouts: Sequence[Record], *, now: str, policy_epoch: int, contexts: Sequence[int] = CONTEXTS,
    sequences: Sequence[int] = SEQUENCES, batches: Sequence[int] = BATCHES,
) -> Record:
    """Sweep contexts, sequences and batches for each build. One precision is one build, with its own layout."""
    if not layouts or any(not values or min(values) < 1 or len(set(values)) != len(values) for values in (contexts, sequences, batches)):
        raise ContractError("invalid_sweep")
    for record, kind in [(host, HOST), *((item, LAYOUT) for item in layouts)]:
        _check(record)
        if record["envelope"]["kind"] != kind:
            raise ContractError("unknown_kind")
    if len({item["envelope"]["digest"] for item in layouts}) != len(layouts):
        raise ContractError("invalid_sweep")
    machine = host["payload"]
    missing = [f"host/{name}" for name in _unknown(machine)]
    # A record from the future says as little about now as an old one.
    if not host["envelope"]["created_at"] <= now < machine["expires_at"]:
        missing.append("host/stale")
    room, unified = None if missing else usable(machine), machine["memory"] == "unified"
    rows = []
    for item in sorted(layouts, key=lambda record: str(record["envelope"]["digest"])):
        said = item["payload"]
        unknown = [*_unknown(said), *missing]
        ready = room is not None and not unknown
        if ready and cache_bytes(said["cache"], 1) == 0:
            raise ContractError("contradictory_layout")
        rows.append({
            "layout": item["envelope"]["digest"], "build": said["build"], "precision": said["precision"],
            "status": "ASSESSED" if ready else "UNASSESSED", "unknown": sorted(unknown),
            "assumed": sorted([*_assumed(said), *(f"host/{name}" for name in _assumed(machine))]),
            "combinations": [
                _combine(said, room, unified, context, number, batch)
                for context in sorted(contexts) for batch in sorted(batches) for number in sorted(sequences)
            ] if ready and room is not None else [],
            "most_sequences": [
                {"context_tokens": context, "batch_tokens": batch, "sequences": _most(said, room, unified, context, batch)}
                for context in sorted(contexts) for batch in sorted(batches)
            ] if ready and room is not None else [],
        })
    return _seal(CAPACITY, host["envelope"]["subject"]["id"].split(":")[-1], {
        "authorizes_run": False, "host": host["envelope"]["digest"], "planned_at": now,
        "usable": None if room is None else {"ram_bytes": room.ram, "accelerator_bytes": room.accelerator}, "builds": rows,
    }, now, policy_epoch, [reference("host", host), *(reference("layout", item) for item in layouts)], "estimate_only")


def feasible(report: Record, layout: str, *, context_tokens: int, sequences: int, batch_tokens: int) -> dict[str, Any]:
    """Look up one combination. Raises unless it was assessed and fits. The answer is still only an estimate."""
    verify(report)
    if report["envelope"]["kind"] != CAPACITY:
        raise ContractError("unknown_kind")
    build = next((item for item in report["payload"]["builds"] if item["layout"] == layout), None)
    if build is None or build["status"] != "ASSESSED":
        raise ContractError("capacity_unassessed")
    wanted = (context_tokens, sequences, batch_tokens)
    row = next((item for item in build["combinations"] if (item["context_tokens"], item["sequences"], item["batch_tokens"]) == wanted), None)
    if row is None:
        raise ContractError("capacity_unassessed")
    if not row["feasible"]:
        raise ContractError("capacity_exceeded")
    return dict(row)

def plan_workload(
    host: Record, layout: Record, limits: WorkloadLimits, request: TokenBudget, *,
    now: str, policy_epoch: int, active: Sequence[TokenBudget] = (), waiting: int = 0,
    service_budget_ms: int | None = None, throughput: Throughput | None = None,
) -> dict[str, Any]:
    """Plan a request against current reservations and FIFO queue limits. The result gives no authorization.

    Active entries are full reservations. The optional time budget covers service, with queue time excluded.
    A timed request cannot be queued here because its future concurrency and service rate are unknown.
    """
    for record, kind in ((host, HOST), (layout, LAYOUT)):
        _check(record)
        if record["envelope"]["kind"] != kind:
            raise ContractError("unknown_kind")
    current = parse_time(now)
    if (
        any(type(n) is not int or n < 1 for n in (limits.batch_tokens, limits.running))
        or any(type(n) is not int or n < 0 for n in (limits.waiting, waiting))
        or limits.running > limits.batch_tokens or len(active) > limits.running or waiting > limits.waiting
        or (service_budget_ms is not None and (type(service_budget_ms) is not int or service_budget_ms < 1))
    ):
        raise ContractError("invalid_workload_limits")
    budgets = (*active, request)
    if any(type(n) is not int or n < 1 for tokens in budgets for n in (tokens.prompt, tokens.output)):
        raise ContractError("invalid_tokens")

    machine, model = host["payload"], layout["payload"]
    synthetic = machine["synthetic"] or model["synthetic"]
    facts = {
        "host": host["envelope"]["digest"], "layout": layout["envelope"]["digest"],
        "authorizes_run": False, "synthetic": synthetic,
    }

    def result(status: str, reasons: list[str], need: Need | None = None, duration: int | None = None) -> dict[str, Any]:
        return {
            **facts, "status": status, "reasons": sorted(reasons),
            "required_bytes": None if need is None else {"ram": need.ram, "accelerator": need.accelerator},
            "estimated_service_ms": duration,
        }

    unknown = [*(f"host/{path}" for path in _unknown(machine)), *(f"layout/{path}" for path in _unknown(model))]
    if not parse_time(host["envelope"]["created_at"]) <= current < parse_time(machine["expires_at"]):
        unknown.append("host/stale")
    if any(record["envelope"]["policy_epoch"] != policy_epoch for record in (host, layout)):
        unknown.append("stale_policy_epoch")
    if not machine["synthetic"]:
        unknown.extend(f"host/{name}/unmeasured" for name in ("ram_bytes", "accelerator_bytes")
                       if machine[name]["basis"] != "measured")
    if unknown:
        return result("UNASSESSED", unknown)

    if any(tokens.prompt + tokens.output > model["context_tokens"] for tokens in active):
        raise ContractError("invalid_active_reservation")
    if request.prompt + request.output > model["context_tokens"]:
        return result("REJECTED", ["context_exceeded"])

    unified, room = machine["memory"] == "unified", usable(machine)
    fixed = fixed_bytes(model, limits.batch_tokens, unified)
    reservations = [cache_bytes(model["cache"], budget.prompt + budget.output) for budget in budgets]
    if min(reservations) == 0:
        raise ContractError("contradictory_layout")
    held = fixed + _place(model, sum(reservations[:-1]))
    alone = fixed + _place(model, reservations[-1])
    if active and any(left < 0 for _, left in _over(held, room, unified)):
        raise ContractError("invalid_active_reservation")
    if short := [f"{name}_capacity_exceeded" for name, left in _over(alone, room, unified) if left < 0]:
        return result("REJECTED", short, alone)

    combined = held + _place(model, reservations[-1])
    if waiting or len(active) == limits.running or any(left < 0 for _, left in _over(combined, room, unified)):
        if waiting == limits.waiting:
            return result("REJECTED", ["queue_full"], combined)
        if service_budget_ms is not None:
            return result("UNASSESSED", ["queued_service_time_unknown"], combined)
        return result("QUEUE", ["wait_for_capacity"], combined)

    duration = None
    if service_budget_ms is not None:
        if throughput is None:
            return result("UNASSESSED", ["throughput_missing"], combined)
        if any(type(value) is not int or value < 1 for value in (throughput.prompt_per_second, throughput.output_per_second)):
            raise ContractError("invalid_throughput")
        if (
            throughput.host_digest != facts["host"] or throughput.layout_digest != facts["layout"]
            or throughput.batch_tokens != limits.batch_tokens or throughput.running != len(budgets)
            or not parse_time(throughput.observed_at) <= current < parse_time(throughput.expires_at)
        ):
            return result("UNASSESSED", ["throughput_stale_or_incompatible"], combined)
        duration = (
            -(-1000 * sum(tokens.prompt for tokens in budgets) // throughput.prompt_per_second)
            -(-1000 * sum(tokens.output for tokens in budgets) // throughput.output_per_second)
        )
        if duration > service_budget_ms:
            return result("REJECTED", ["service_budget_exceeded"], combined, duration)
    return result("FITS", [], combined, duration)
