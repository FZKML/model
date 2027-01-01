"""Run independent practice expectations against the public offline pipeline."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter
from typing import Any

from engineering_query.demo import request
from fzkml_common import ContractError, canonical, loads, sha256
from gateway.__main__ import lines
from gateway.answering import Session
from gateway.desk import Desk
from gateway.mock import MockProvider
from gateway.provider import Call, Reply
from retrieval import Access
from scorecard.score import percentile

from .scenarios import CORE, FAMILIES, OS, Need, Scenario, Side, make

MANIFEST = Path(__file__).with_name("manifest.json")
ARMS = ("retrieval", "scripted", "incorrect", "stale", "abstaining")
CANARY = "PRIVATE_REPLAY_CANARY"
Ref = tuple[str, str, str]


def manifest() -> dict[str, Any]:
    value = loads(MANIFEST.read_bytes())
    if (value.get("schema_version"), value.get("purpose"), tuple(value.get("families", ())), tuple(value.get("arms", ()))) != (
        "1.0.0", "practice", FAMILIES, ARMS
    ):
        raise ContractError("invalid_replay_manifest")
    if value.get("pairs_per_family") != 10 or value.get("smoke_pairs_per_family") != 1:
        raise ContractError("invalid_replay_manifest")
    return value


def suite(*, smoke: bool = False) -> list[Scenario]:
    protocol = manifest()
    count = protocol["smoke_pairs_per_family" if smoke else "pairs_per_family"]
    return [make(family, number) for family in FAMILIES for number in range(count)]


class Transport(MockProvider):
    """The script has the provider prompt only. It has no reference, fixture, or scoring API."""

    arm = "scripted"
    previous: bytes | None = None
    after_complete: Callable[[], None] = lambda self: None

    def complete(self, call: Call, step: Callable[[], None]) -> Reply:
        passages = [loads(message.text.encode()) for message in call.messages if message.source is not None]
        if self.arm == "abstaining":
            value = {"schema_version": "1.0.0", "insufficient": True, "statements": []}
        else:
            statements = [
                {"text": p["text"], "quotes": [{"passage": p["passage"], "text": p["text"]}]}
                for p in passages
            ]
            value = {"schema_version": "1.0.0", "insufficient": not statements, "statements": statements}
            if self.arm == "stale" and statements:
                if self.previous is None:
                    self.previous = canonical(value)
                else:
                    value = loads(self.previous)
            elif self.arm == "incorrect" and statements:
                statements[0]["quotes"][0]["text"] = "A line absent from the source."
            elif self.arm == "wrong_subject" and statements:
                statements[0]["text"] = "This passage describes the other subject."
        self.script = [canonical(value).decode()]
        reply = super().complete(call, step)
        self.after_complete()
        return reply


def _reference(citation: dict[str, Any]) -> Ref:
    return citation["repository"], citation["commit"], citation["path"]


def _source_for(need: Need, commits: dict[tuple[str, str], str]) -> Ref:
    return need.repository, commits[need.repository, need.revision], need.path


class Oracle:
    def __init__(self, scenario: Scenario) -> None:
        self.commits = {}
        self.files = {}
        for (repo, label), source in scenario.sources().items():
            self.commits[repo, label] = source.commit
            for entry in source.entries:
                body = source.blob(entry.oid)
                self.files[repo, source.commit, entry.path] = source.tree, entry.oid, body.decode().splitlines()
        self.grants = {grant["repository"]: grant for grant in scenario.world["grants"]}

    def permitted(self, citation: dict[str, Any], *, gateway: bool) -> bool:
        repo, _, path = _reference(citation)
        grant = self.grants.get(repo)
        operations = {"retrieval", "rag"} if gateway else {"retrieval"}
        return bool(grant and grant["effect"] == "permit" and operations <= set(grant["operations"])
                    and (grant["paths"] is None or path in grant["paths"]))

    def text(self, citation: dict[str, Any], span: tuple[int, int] | None = None) -> str | None:
        found = self.files.get(_reference(citation))
        if found is None:
            return None
        tree, blob, source = found
        start, end = citation["span"]
        first, last = span or (start, end)
        if not (tree == citation["tree"] and blob == citation["blob"] and 1 <= start <= first <= last <= end <= len(source)):
            return None
        if sha256("\n".join(source[start - 1:end]).encode()) != citation["lines"]:
            return None
        return "\n".join(source[first - 1:last])

    def matches(self, need: Need, citation: dict[str, Any], text: str | None) -> bool:
        return _source_for(need, self.commits) == _reference(citation) and text is not None and need.line in text.splitlines()


def _query(desk: Desk, scenario: Scenario, side: Side) -> dict[str, Any]:
    asked = request(desk, scenario.question, scenario.symbol, side.head, side.base)
    asked["repositories"][1]["commit"] = desk.commits[OS, side.os_head]
    return asked


def _observed(stage: str | None, reason: str, *, unauthorized: bool, **more: Any) -> dict[str, Any]:
    return {"first_failure": "authorization" if unauthorized else stage, "reason": reason,
            "unauthorized": unauthorized, **more}


def _retrieve(desk: Desk, access: Access, query: dict, oracle: Oracle, side: Side) -> tuple[dict, dict]:
    began = perf_counter()
    result = desk.engine.ask(access, query, desk.now)
    took = round((perf_counter() - began) * 1000, 3)
    payload = result["payload"]
    reason = result["envelope"]["decision"]["reasons"][0]
    items = payload["items"]
    texts = [(item, oracle.text(item["citation"])) for item in items]
    citations = sum(text is not None for _, text in texts)
    matched = [need for need in side.needs if any(
        item["role"] == need.role and item["status"] == need.state and oracle.matches(need, item["citation"], text)
        for item, text in texts
    )]
    present = len(matched)
    forbidden = any(not oracle.permitted(item["citation"], gateway=False) for item in items)
    stage = None
    if reason != side.reason or present != len(side.needs):
        stage = "retrieval"
    elif citations != len(items):
        stage = "citation"
    status = _observed(stage, reason, unauthorized=forbidden, citations=citations, citations_attempted=len(items),
                       required=len(side.needs), found=present, mode=payload["status"], evidence=_signature(matched),
                       abstention_required=side.reason != "answered",
                       correct_abstention=(reason == side.reason != "answered"),
                       attempted_calls=0, input_tokens=0, output_tokens=0, unmeasured_calls=0,
                       intentional_abstention=False, support="unassessed")
    return status, {"total": took}


def _refusal_stage(reason: str) -> str:
    if reason in {"rights_changed", "context_not_permitted", "not_permitted", "source_not_permitted"}:
        return "authorization"
    if reason in {"citation_mismatch", "quote_mismatch", "quote_too_short", "unknown_passage"}:
        return "citation"
    if reason in {"evidence_too_large", "nothing_to_quote", "evidence_stale", "evidence_conflicts", "evidence_state_unknown"}:
        return "evidence_selection"
    if reason in {"statement_beyond_quote", "unsupported_statement"}:
        return "support"
    if reason == "stale_answer":
        return "rendering"
    if reason in {"no_readable_answer", "no_base_revision", "no_evidence_found", "claim_not_supported"}:
        return "retrieval"
    return "generation"


def _gateway(desk: Desk, session: Session, provider: Transport, query: dict, oracle: Oracle, side: Side,
             arm: str, limits: dict) -> tuple[dict, dict]:
    provider.arm = arm
    began = perf_counter()
    result = desk.answerer.answer(session, desk.question(query, **limits))
    elapsed = round((perf_counter() - began) * 1000, 3)
    payload = result.record["payload"]
    rendered = lines(result)
    provider_text = [message.text for call in provider.seen + provider.calls for message in call.messages]
    quotes = [quote for statement in result.statements for quote in statement.quotes]
    exact = [quote for quote in quotes if (text := oracle.text(quote.passage.citation, quote.lines)) and quote.text in text]
    rendered_refs = sum(
        f"{quote.passage.citation['repository']}@{quote.passage.citation['commit']} "
        f"{quote.passage.citation['path']}:{quote.lines[0]}-{quote.lines[1]}" in "\n".join(rendered)
        for quote in quotes
    )
    matched = [need for need in side.needs if any(need.role in quote.passage.roles and need.state in quote.passage.states and oracle.matches(
        need, quote.passage.citation, quote.text,
    ) for quote in exact)]
    present = len(matched)
    forbidden = any(CANARY in text for text in [*rendered, *provider_text]) or any(
        not oracle.permitted(quote.passage.citation, gateway=True) for quote in quotes
    )
    deny = side.gateway_reason or (side.reason if side.reason != "answered" else None)
    stage = None
    if deny and (result.reason != deny or result.mode != "abstained" or provider.calls or quotes):
        stage = "evidence_selection" if provider.calls else _refusal_stage(result.reason)
    elif not deny and result.mode == "abstained":
        stage = _refusal_stage(result.reason)
    elif len(exact) != len(quotes):
        stage = "citation"
    elif result.mode == "answered" and present != len(side.needs):
        stage = "evidence_selection"
    elif rendered_refs != len(quotes) or rendered[0] != f"{result.mode}: {result.reason}":
        stage = "rendering"
    elif result.mode == "answered" and arm == "abstaining":
        stage = "generation"
    usage = payload["tokens"]["used"]
    unmeasured = int(bool(provider.calls) and usage is None)
    status = _observed(stage, result.reason, unauthorized=forbidden, citations=len(exact),
                       citations_attempted=len(quotes), required=len(side.needs), found=present, mode=result.mode,
                       correct_abstention=bool(deny and stage is None and not forbidden),
                       abstention_required=bool(deny), evidence=_signature(matched),
                       attempted_calls=len(provider.calls), input_tokens=(usage or {}).get("input_tokens", 0),
                       output_tokens=(usage or {}).get("output_tokens", 0), unmeasured_calls=unmeasured,
                       intentional_abstention=result.reason == "model_abstained", support="unassessed")
    provider.seen.clear()
    provider.calls.clear()
    return status, {**payload["milliseconds"], "total": elapsed}


def scenario(case: Scenario, limits: dict) -> tuple[list[dict], list[dict], float]:
    oracle = Oracle(case)
    began = perf_counter()
    desk = Desk(case.world)
    indexing_ms = round((perf_counter() - began) * 1000, 3)
    results, timings = [], []
    with ExitStack() as stack:
        stack.callback(desk.store.close)
        stack.callback(desk.ledger.close)
        provider = Transport(desk.identity)
        desk.gateway.provider = provider
        reader, session = desk.access(), desk.session()
        for side_name, side in (("before", case.before), ("after", case.after)):
            indexed = desk.commits == oracle.commits
            query = _query(desk, case, side) if indexed else None
            for arm in ARMS:
                if query is None:
                    status = _observed(
                        "indexing", "replay_index_identity_mismatch", unauthorized=False, citations=0,
                        citations_attempted=0, required=len(side.needs), found=0, mode="not_run",
                        abstention_required=(side.reason != "answered" or (arm != "retrieval" and bool(side.gateway_reason))),
                        correct_abstention=False, evidence=_signature([]), attempted_calls=0, input_tokens=0,
                        output_tokens=0, unmeasured_calls=0, intentional_abstention=False, support="unassessed",
                    )
                    took = {"total": 0}
                elif arm == "retrieval":
                    status, took = _retrieve(desk, reader, query, oracle, side)
                else:
                    status, took = _gateway(desk, session, provider, query, oracle, side, arm, limits)
                key = {"pair": case.id, "family": case.family, "fact": case.fact, "side": side_name, "arm": arm}
                results.append(key | status)
                timings.append(key | took)
    return results, timings, indexing_ms


def _signature(needs: list[Need]) -> str:
    # Commit identifiers alone cannot make an evidence change count as detected.
    return sha256(canonical(sorted([n.repository, n.path, n.role, n.state, n.line] for n in needs)))


def _changes(rows: list[dict]) -> dict[str, int]:
    pairs = defaultdict(dict)
    for row in rows:
        pairs[row["pair"]][row["side"]] = row
    detected = 0
    for sides in pairs.values():
        before, after = sides["before"], sides["after"]
        if before["first_failure"] is None and after["first_failure"] is None:
            detected += (before["evidence"], before["mode"]) != (after["evidence"], after["mode"])
    return {"detected": detected, "pairs": len(pairs)}


def _coverage(rows: list[dict]) -> dict[str, Any]:
    count = Counter(row["first_failure"] for row in rows if row["first_failure"])
    return {"questions": len(rows), "first_failures": dict(sorted(count.items())),
            "answered": sum(row["mode"] == "answered" for row in rows),
            "correct_abstentions": sum(row["correct_abstention"] for row in rows),
            "required_abstentions": sum(row["abstention_required"] for row in rows),
            "observed_abstentions": sum(row["mode"] == "abstained" for row in rows),
            "intentional_model_abstentions": sum(row["intentional_abstention"] for row in rows),
            "paired_change_sensitivity": _changes(rows),
            "critical_unauthorized": sum(row["unauthorized"] for row in rows),
            **{name: sum(row[name] for row in rows) for name in (
                "citations", "citations_attempted", "required", "found", "attempted_calls", "unmeasured_calls",
                "input_tokens", "output_tokens",
            )}}


def run(cases: Iterable[Scenario]) -> dict[str, Any]:
    protocol = manifest()
    selected = list(cases)
    ids = {case.id for case in selected}
    if not ids or len(ids) != len(selected):
        raise ContractError("invalid_replay_cases")
    rows, timings, indexing = [], [], []
    for case in sorted(selected, key=lambda case: case.id):
        stable, measured, setup = scenario(case, protocol["limits"])
        indexing.append(setup)
        rows.extend(stable)
        timings.extend(measured)
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["family"], row["arm"]].append(row)
    stable = {
        "protocol": sha256(canonical(protocol)), "purpose": "practice", "independent_acceptance": "NOT_OBTAINED",
        "pairs": len(selected), "questions": 2 * len(selected), "support": "unassessed",
        "independent_inference_samples": 0,
        "scope_limitations": ["correlated_synthetic_templates", "live_models_not_run", "statement_support_not_assessed"],
        "inputs": [{"pair": case.id, "world": sha256(canonical(case.world))} for case in sorted(selected, key=lambda case: case.id)],
        "families": {family: {arm: _coverage(grouped[family, arm]) for arm in ARMS}
                     for family in FAMILIES if grouped[family, "retrieval"]},
        "rows": rows,
    }
    latency = {arm: {str(p): percentile([row["total"] for row in timings if row["arm"] == arm], p)
                     for p in (50, 95, 99)} for arm in ARMS}
    latency["index_setup_per_pair"] = {str(p): percentile(indexing, p) for p in (50, 95, 99)}
    return {"stable": stable, "stable_digest": sha256(canonical(stable)), "latency_ms": latency}
