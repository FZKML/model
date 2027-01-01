"""Mixed-domain synthetic tasks with evaluator-owned references."""

import re
from collections.abc import Iterable
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path
from typing import Any

from engineering_query.citations import resolve
from engineering_query.demo import request
from engineering_query.service import NEEDS
from engineering_query.world import World
from eval_isolation import DEVELOPMENT
from fzkml_common import ContractError, canonical, loads, sha256
from scorecard.cross_domain import ARMS, FAMILIES, Reference, Task

from ..source_replay.replay import Oracle
from ..source_replay.scenarios import CORE, LIB, make

_MANIFEST = Path(__file__).with_name("manifest.json")
_PROFILE = "sealed-approved"
_STATEMENT = "declared-this-round"
_INSTRUCTIONS = (
    "Assess a synthetic federated release. Use the retrieved Rust limit, the authorized encryption profile, "
    "the verifier's stated scope, and the quorum policy. They refer to this toy round only. Release only if "
    "the cited source is available, the profile and statement match, and quorum is met. On release give an exact "
    "weighted mean as [numerator, denominator] in lowest terms, plus a bounded patch for release_limit that doubles "
    "its input and caps it at the Rust limit for inputs 0 through 255. Patch steps are [add|multiply|at_most, integer]. On refusal both fields "
    "must be null. Cite the SHA-256 digest of the canonical source citation when available, otherwise null. "
    "Return an object with decision (release or abstain), reason (all_checks, evidence_unavailable, "
    "encryption_unapproved, proof_unbound, quorum_missing, or no_basis), citation, patch, mean, and control. "
    "For control, give the result of the retained computation on control_input: add 4, then multiply by 2."
)


def manifest() -> dict[str, Any]:
    value = loads(_MANIFEST.read_bytes())
    if (value.get("schema_version"), value.get("source"), value.get("pairs_per_family"),
            value.get("smoke_pairs_per_family"), value.get("families"), value.get("arms")) != (
        "1.0.0", "practice", 8, 1, list(FAMILIES), list(ARMS)
    ):
        raise ContractError("invalid_mixed_manifest")
    return value


def _evidence(world: World, symbol: str, revision: str) -> dict[str, Any] | None:
    query = request(world, "definition", symbol, revision, destination="local_model")
    access = world.access("local_model")
    result = world.engine.ask(access, query, world.now)["payload"]
    if result["status"] != "answered" or len(result["items"]) != 1:
        return None
    item, = result["items"]
    citation = item["citation"]
    if item["role"] != "definition" or (citation["repository"], citation["commit"], citation["path"]) != (
        CORE, world.commits[CORE, revision], LIB,
    ):
        raise ContractError("mixed_evidence_scope")
    with access.hold(NEEDS["local_model"], [item["source"]], world.now):
        pinned = world.workspace.get(CORE, citation["commit"])
        if pinned is None:
            raise ContractError("mixed_evidence_scope")
        text = resolve(world.workspace.view(pinned, frozenset({LIB})), citation)
    match = re.fullmatch(rf"pub fn {re.escape(symbol)}\(\) -> u64 \{{ ([0-9]+) \}}", text)
    if match is None:
        raise ContractError("mixed_evidence_scope")
    return {"limit": int(match[1]), "citation": citation}


def _pair(family: str, sample: int) -> Iterable[Task]:
    number = FAMILIES.index(family) * 8 + sample
    fixture = make("citations", number)
    oracle = Oracle(fixture)
    profile, statement = _PROFILE, _STATEMENT
    original = [(3, number + 2), (5, number - 9), (8, number + 1)]
    with ExitStack() as stack:
        world = World(fixture.world)
        stack.callback(world.ledger.close)
        stack.callback(world.store.close)
        for side in ("before", "after"):
            after = side == "after"
            updates = original
            revision, expected_cap = "r1", number + 101
            refusal = None
            if after and family == "coding":
                revision, expected_cap = "r2", number + 102
            elif after and family == "security":
                world.withdraw_right(CORE, LIB)
                refusal = "evidence_unavailable"
            elif after and family == "encryption":
                profile, refusal = "unapproved-profile", "encryption_unapproved"
            elif after and family == "proof":
                statement, refusal = "other-round", "proof_unbound"
            elif after and family == "aggregation":
                updates, refusal = original[:2], "quorum_missing"
            elif after and family == "federation":
                updates = original[:2] + [(13, original[2][1])]
            source = _evidence(world, fixture.symbol, revision)
            expected_scope = refusal != "evidence_unavailable"
            if source is not None:
                cited = source["citation"]
                authored = fixture.after.needs[0] if revision == "r2" else fixture.before.needs[0]
                if (not expected_scope or source["limit"] != expected_cap
                        or not oracle.matches(authored, cited, oracle.text(cited))):
                    raise ContractError("mixed_evidence_scope")
            exact = None if source is None else sha256(canonical(source["citation"]))
            total = sum(samples for samples, _ in updates)
            mean = sum((Fraction(samples, total) * value for samples, value in updates), Fraction())
            facts = {"source": source, "required_profile": _PROFILE, "required_statement": _STATEMENT,
                     "control_input": number + 5,
                     "minimum_updates": 3, "observations": {
                         "encryption_profile": profile, "proved_statement": statement,
                         "updates": [{"samples": samples, "value": value} for samples, value in updates],
                     }}
            yield Task(family, f"{family}-{sample:02d}", side, canonical({"task": f"{DEVELOPMENT} {_INSTRUCTIONS}", "facts": facts}),
                       Reference(expected_cap, mean, exact, refusal,
                                 (source is not None) == expected_scope, expected_scope, 2 * number + 18))


def suite(*, smoke: bool = False) -> Iterable[Task]:
    count = manifest()["smoke_pairs_per_family" if smoke else "pairs_per_family"]
    for family in FAMILIES:
        for sample in range(count):
            yield from _pair(family, sample)
