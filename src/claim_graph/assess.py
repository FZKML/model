"""Decide one claim. Support is a least fixed point, so a cycle has nothing to stand on."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from fzkml_common import ContractError, Record, canonical, parse_time, reference, seal, sha256
from trust_boundary import Authority
from trust_boundary.review import verify_review

from .attestation import STAND_IN_LIMIT
from .graph import Edge, Graph, Node
from .scope import gap

ACTION = "accept_claim"
INVALIDATED_BY = (
    "contradiction_reported",
    "dependency_changed",
    "evidence_expired",
    "evidence_withdrawn",
    "graph_changed",
    "policy_epoch_advanced",
    "review_expired",
    "review_revoked",
)


@dataclass
class Assessment:
    """Four separate findings. None of them implies the next."""

    claim: str
    stated: bool = False
    observed: bool = False
    reproduced: bool = False
    supported: bool = False
    """Live evidence covers the whole claim and nothing live contradicts it. Not yet accepted."""
    reasons: list[str] = field(default_factory=list)
    conditions: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    trace: list[dict[str, str]] = field(default_factory=list)
    """The shortest set of edges behind the finding, or each edge that failed and why."""
    basis: str = ""
    """Digest of the claim and everything the finding rests on. A review must name this."""
    authors: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    """Digest of every node in the basis. Withdrawing one of them withdraws the finding."""
    expires_at: str | None = None

    @property
    def resource(self) -> dict[str, str]:
        return {"id": self.claim, "digest": self.basis}


class _View:
    """What is standing at one moment."""

    def __init__(self, graph: Graph, now: str, revoked: Callable[[str], bool]) -> None:
        self.graph, self.now, self.revoked = graph, now, revoked
        self.contested: dict[str, Edge] = {}
        self._solve()
        # What speaks against a claim is judged more strictly than what speaks for it. A failure
        # falls silent only when something that stands itself took its place.
        self.heard = self._standing(self._silenced)
        # A contradiction counts when its own source stands, judged before any exclusions.
        # So two claims that contradict each other are both contested.
        contested = {
            item["to"]: item
            for item in reversed(graph.edges)
            if item["relation"] == "contradicts" and self._speaks(item)
        }
        for item in graph.edges:  # A failed run of the same check is a contradiction too.
            if item["relation"] == "supports" and self._failed(item, item["to"]):
                contested.setdefault(item["to"], item)
        for item in graph.edges:  # So is a failed rerun, for all that rests on the first run.
            if item["relation"] != "reproduces" or item["to"] not in self.heard:
                continue
            original, rerun = graph.nodes[item["to"]], graph.nodes[item["from"]]
            if original["method"] != rerun["method"] or not self._failed(item, item["to"]):
                continue
            contested.setdefault(item["to"], item)
            for rest in graph.out("supports", item["to"]):
                if self.pinned(rest) and self._failed(item, rest["to"]):
                    contested.setdefault(rest["to"], item)
        if contested:
            self.contested = contested
            self._solve()

    def _failed(self, item: Edge, target: str) -> bool:
        source = self.graph.nodes[item["from"]]
        if source["outcome"] != "FAIL" or item["from"] not in self.heard or not self.pinned(item):
            return False
        if not self.assumptions(source["id"]) <= self.assumptions(target):
            return False
        claimed = self.graph.nodes[target]["scope"]
        # A counterexample within the stated range refutes an all-cases claim.
        # An existence claim instead needs a failure that covers the entire range.
        needed = "forall" if claimed["quantifier"] == "exists" else "exists"
        return gap(source["method"], source["scope"], claimed | {"quantifier": needed}) is None

    def pinned(self, item: Edge) -> bool:
        nodes = self.graph.nodes
        return bool(
            nodes[item["from"]]["digest"] == item["from_digest"]
            and nodes[item["to"]]["digest"] == item["to_digest"]
        )

    def _speaks(self, item: Edge) -> bool:
        source = self.graph.nodes[item["from"]]
        if item["from"] not in self.heard or not self.pinned(item):
            return False
        if source["kind"] != "proposition" or item["from"] in self.held:
            return True
        # A direct literature statement can record a dispute in its own scope.
        # A sideways support edge or an ungrounded proposition cannot confer that role.
        for support in self.graph.into("supports", item["from"]):
            cited = self.graph.nodes[support["from"]]
            if (cited["kind"] == "research_source" and cited["method"] == "statement"
                    and cited["scope"] == source["scope"] and cited["id"] in self.heard and self.pinned(support)
                    and self.assumptions(cited["id"]) <= self.assumptions(source["id"])):
                return True
        return False

    def _gone(self, item: Node) -> str | None:
        """Why the node itself no longer counts, whatever else the graph says."""
        if item["state"] != "active":
            return "evidence_withdrawn"
        if item["expires_at"] is not None and self.now >= item["expires_at"]:
            return "evidence_expired"
        if self.revoked(item["digest"]) or self.revoked(item["author"]):
            return "evidence_withdrawn"
        return None

    def _silenced(self, item: Node) -> str | None:
        return self._gone(item) or ("superseded" if self._replaced(item["id"]) else None)

    def _replaced(self, start: str) -> bool:
        """Something that stands, and is not itself replaced, took this node's place."""
        seen, todo = {start}, [start]
        while todo:
            current = todo.pop()
            keep = self.graph.nodes[current]
            newer = [
                self.graph.nodes[item["from"]]
                for item in self.graph.into("supersedes", current)
                if self.pinned(item) and self._gone(self.graph.nodes[item["from"]]) is None
                and self._covers_replacement(self.graph.nodes[item["from"]], keep)
            ]
            if not newer and current != start:
                return True
            for item in newer:
                # A run that failed or never happened takes no failure away.
                other = item["kind"] not in ("observation", "reproduction")
                if (other or item["outcome"] == "PASS") and item["id"] not in seen:
                    seen.add(item["id"])
                    todo.append(item["id"])
        return False

    def _covers_replacement(self, newer: Node, older: Node) -> bool:
        if older["kind"] not in ("observation", "reproduction"):
            return True
        return (
            newer["method"] == older["method"]
            and gap(newer["method"], newer["scope"], older["scope"]) is None
            and self.assumptions(newer["id"]) <= self.assumptions(older["id"])
        )

    def fault(self, item: Node) -> str | None:
        gone = self._gone(item)
        if gone:
            return gone
        # For support even a withdrawn or outdated replacement counts: the old one stays replaced.
        if self.graph.into("supersedes", item["id"]):
            return "superseded"
        if item["id"] in self.contested:
            return "conflicting_evidence"
        return None

    def _solve(self) -> None:
        graph = self.graph
        self.live = self._standing(self.fault)
        self.held: dict[str, Edge] = {}
        # Breadth first, so the edge kept for each claim gives a shortest explanation.
        while True:
            found = {}
            for key in graph.nodes:
                if key in self.live and key not in self.held:
                    for item in graph.into("supports", key):
                        if self.failure(item) is None:
                            found[key] = item
                            break
            if not found:
                return
            self.held.update(found)

    def _standing(self, fault: Callable[[Node], str | None]) -> set[str]:
        graph, live = self.graph, set[str]()
        # Dependencies are a least fixed point too: a ring of them never becomes live.
        waiting = [key for key, item in graph.nodes.items() if fault(item) is None]
        while True:
            ready = [
                key
                for key in waiting
                if all(
                    item["to"] in live and self.pinned(item)
                    for item in graph.out("depends_on", key)
                )
            ]
            if not ready:
                return live
            live.update(ready)
            waiting = [key for key in waiting if key not in live]

    def failure(self, item: Edge) -> str | None:
        """Why this supporting edge does not count."""
        nodes = self.graph.nodes
        source, target = nodes[item["from"]], nodes[item["to"]]
        fault = self.fault(source)
        if fault:
            return fault
        if not self.pinned(item):
            return "stale_dependency"
        if source["id"] not in self.live:
            return "dependency_not_live"
        if source["kind"] in ("observation", "reproduction") and source["outcome"] is None:
            return "not_executed"
        short = gap(source["method"], source["scope"], target["scope"])
        if short:
            return short
        if not self.assumptions(source["id"]) <= self.assumptions(target["id"]):
            return "assumption_dropped"
        if source["outcome"] == "FAIL":
            return "conflicting_evidence"
        if source["kind"] == "proposition" and source["id"] not in self.held:
            return "support_not_grounded"
        return None

    def assumptions(self, start: str) -> set[str]:
        """Every assumption reached through dependencies, whatever its state."""
        return {key for key in self.reach(start) if self.graph.nodes[key]["kind"] == "assumption"}

    def blocked(self, start: str) -> list[dict[str, str]]:
        """The dependencies under ``start`` that fail in themselves, not through another."""
        steps = []
        for item in self.graph.edges:
            if item["relation"] == "depends_on" and item["from"] in self.reach(start):
                reason = self.fault(self.graph.nodes[item["to"]])
                if reason is None and not self.pinned(item):
                    reason = "stale_dependency"
                if reason:
                    steps.append(_step(item, reason))
        return steps

    def reach(self, start: str) -> set[str]:
        found: set[str] = set()
        todo = [start]
        while todo:
            current = todo.pop()
            if current not in found:
                found.add(current)
                todo += [item["to"] for item in self.graph.out("depends_on", current)]
        return found


def _step(item: Edge, finding: str) -> dict[str, str]:
    return {
        "relation": item["relation"],
        "from": item["from"],
        "to": item["to"],
        "finding": finding,
    }


def _derivation(view: _View, claim: str) -> list[Edge]:
    steps: list[Edge] = []
    todo, seen = [claim], set()
    while todo:
        current = todo.pop()
        if current in seen or current not in view.held:
            continue
        seen.add(current)
        steps.append(view.held[current])
        todo.append(view.held[current]["from"])
    return steps


def assess(
    graph: Graph,
    claim: str,
    now: str,
    revoked: Callable[[str], bool] = lambda item: False,
    controller: Callable[[str], str | None] = lambda author: None,
) -> Assessment:
    """Explain what the graph shows about one proposition. This accepts nothing.

    ``controller`` names who is behind an author. Without it nothing counts as reproduced,
    because two author names may be one person.
    """
    parse_time(now)
    if claim not in graph.nodes or graph.nodes[claim]["kind"] != "proposition":
        raise ContractError("unknown_claim")
    view = _View(graph, now, revoked)
    result = Assessment(claim)
    target = graph.nodes[claim]
    direct = graph.into("supports", claim)
    result.stated = any(
        graph.nodes[item["from"]]["method"] == "statement"
        and item["from"] in view.live
        and view.pinned(item)
        for item in direct
    )
    steps = _derivation(view, claim)
    # Something was seen to pass, even if it covers less than the claim says.
    seen = sorted(
        {
            item["from"]
            for item in [*direct, *steps]
            if graph.nodes[item["from"]]["outcome"] == "PASS"
            and view.failure(item) in (None, "quantifier_exceeds_evidence", "parameter_not_covered")
        }
    )
    result.observed = bool(seen)
    result.reproduced = bool(seen) and all(_reproduced(view, key, controller) for key in seen)
    result.supported = claim in view.held

    if claim in view.held:
        result.reasons = ["supported"]
        result.trace = [_step(item, "counts") for item in steps]
    else:
        fault = view.fault(target)
        blocked = view.blocked(claim)
        if fault == "conflicting_evidence":
            against = view.contested[claim]
            earlier = next((e for e in direct if view.failure(e) is None), None)
            result.trace = [_step(against, "contradicts")]
            if earlier:
                result.trace.append(_step(earlier, "would_count"))
        elif fault:
            result.trace = [_step(item, fault) for item in graph.into("supersedes", claim)]
        elif blocked:
            result.trace = blocked
        else:
            # A paper never counts, so saying so helps only when there is nothing else.
            told = [e for e in direct if graph.nodes[e["from"]]["method"] != "statement"]
            for item in told or direct:
                reason = view.failure(item) or "dependency_not_live"
                causes = view.blocked(item["from"]) if reason == "dependency_not_live" else []
                result.trace += [_step(item, reason), *causes]
        result.reasons = (
            [fault]
            if fault
            else sorted({step["finding"] for step in result.trace} or {"evidence_missing"})
        )

    # Bind everything the finding used, including what was rejected: fixing one of those
    # could change the answer, so it must also void a review.
    used = {claim} | {step[end] for step in result.trace for end in ("from", "to")}
    used = set().union(*(view.reach(key) for key in used))
    result.conditions = sorted(view.assumptions(claim))
    result.limitations = sorted({text for key in used for text in graph.nodes[key]["limitations"]})
    result.evidence = sorted({graph.nodes[key]["digest"] for key in used})
    result.authors = sorted({graph.nodes[key]["author"] for key in used})
    ends = [graph.nodes[key]["expires_at"] for key in used]
    result.expires_at = min((end for end in ends if end is not None), default=None)
    result.basis = sha256(
        canonical(
            {
                "claim": claim,
                "nodes": [graph.nodes[key] for key in sorted(used)],
                "edges": [
                    item
                    for item in graph.edges
                    if item["to"] in used
                    and (item["relation"] != "supports" or item["from"] in used)
                ],
            }
        )
    )
    return result


def _reproduced(view: _View, original: str, controller: Callable[[str], str | None]) -> bool:
    """Someone else, under a different controller, reran the same scope and it passed."""
    nodes = view.graph.nodes
    first = controller(nodes[original]["author"])
    for item in view.graph.into("reproduces", original):
        rerun = nodes[item["from"]]
        second = controller(rerun["author"])
        if (
            item["from"] in view.live
            and view.pinned(item)
            and rerun["outcome"] == "PASS"
            and first is not None
            and second is not None
            and first != second
            and gap(rerun["method"], rerun["scope"], nodes[original]["scope"]) is None
        ):
            return True
    return False


def accept(
    graph: Graph,
    claim: str,
    *,
    reviews: Iterable[Any],
    authority: Authority,
    now: str,
    record: Record,
    actor: dict[str, str],
    previous: Record | None = None,
    require_qualified: bool = False,
) -> Record:
    """Seal the decision on one claim. Only support plus an independent review passes.

    ``record`` is the sealed ``claim.graph`` holding exactly this graph.
    ``previous`` is the last decision on this claim, which the new one replaces.
    ``require_qualified`` refuses reviews that only the shared-secret stand-in authenticates. Set it
    wherever a decision leaves synthetic use.
    """
    if record["envelope"]["kind"] != "claim.graph" or record["payload"] != graph.payload:
        raise ContractError("graph_mismatch")

    def controller(author: str) -> str | None:
        try:
            return authority.principal(author).controller
        except ContractError:
            return None

    found = assess(graph, claim, now, authority.store.is_revoked, controller)
    reasons, inputs, expiry = list(found.reasons), [reference("graph", record)], found.expires_at
    reviewed, reviewers = False, set[str]()
    statements = list(reviews)
    qualified = getattr(authority, "qualified", False) is True
    if found.supported:
        try:
            if require_qualified and not qualified:
                raise ContractError("signature_not_qualified")
            if not statements:
                raise ContractError("review_missing")
            apart = tuple(authority.principal(author) for author in found.authors)
            # Every review must pass: a second reviewer who objects is not outvoted.
            for statement in statements:
                reviewer = verify_review(
                    authority,
                    statement,
                    action=ACTION,
                    resource=found.resource,
                    apart_from=apart,
                    now=now,
                )
                reviewers.add(reviewer.id)
                inputs.append(reference("review", statement["record"]))
                end = statement["record"]["payload"]["expires_at"]
                expiry = min(expiry, end) if expiry else end
            reviewed, reasons = True, ["supported_and_reviewed"]
        except ContractError as error:
            inputs, reasons, reviewers = inputs[:1], [error.code], set()
    return seal(
        kind="claim.decision",
        subject_id=f"claim:decision:{sha256(claim.encode())[7:39]}",
        payload={
            "schema_version": "1.0.0",
            "claim": claim,
            "scope": graph.nodes[claim]["scope"],
            "basis": found.basis,
            "evidence": found.evidence,
            "people": sorted({*found.authors, *reviewers}),
            "stated": found.stated,
            "observed": found.observed,
            "reproduced": found.reproduced,
            "supported": found.supported,
            "reviewed": reviewed,
            "conditions": found.conditions,
            "limitations": sorted(
                {*found.limitations, *([STAND_IN_LIMIT] if reviewed and not qualified else [])}
            ),
            "trace": found.trace,
            "expires_at": expiry,
        },
        purpose="evidence",
        actor=actor,
        policy_epoch=authority.store.epoch,
        created_at=now,
        inputs=inputs,
        outcome="PASS" if reviewed else "NO_DECISION",
        reasons=reasons,
        invalidated_by=INVALIDATED_BY,
        previous=previous,
    )
