"""Read the Core repository's claim files into a graph. Read-only, and it upgrades nothing."""

from collections.abc import Callable
from typing import Any

from fzkml_common import ContractError, canonical, loads, sha256

from .graph import Edge, Graph, Node, edge, node
from .scope import Scope, scope

FILES = ("claims/registry.json", "claims/traceability-v1.json", "governance/closure-ledger-v1.json")
_PROPERTY = {
    "definition": "definition",
    "assumption-theorem": "mathematical",
    "cryptographic-security": "security",
    "implementation-relation": "conformance",
    "empirical-hypothesis": "empirical",
    "adoption-outcome": "adoption",
}
_AUTHOR = "core:maintainer"


def _loads(data: bytes) -> Any:
    try:
        return loads(data)
    except ContractError as error:
        raise ContractError("unreadable_claim_file", error.code) from None


def load_core(commit: str, read: Callable[[str], bytes]) -> tuple[Graph, dict[str, Any]]:
    """Graph of Core's claims at one commit, and a short account of what the files say.

    ``read`` returns the bytes of a path at that commit. Statements in the registry are prose,
    so each claim is read strictly: about every input, with its own id as the predicate. A
    test scoped to named cases therefore never covers it. Narrower scopes are for people to add.
    """
    registry, trace, closure = (_loads(read(path)) for path in FILES)
    records = {item["claim_id"]: item for item in trace["records"]}
    details = {item["evidence_id"]: item for item in trace["evidence"]}
    evidence = {item["id"]: item for item in registry["evidence"]}
    issues = {item["issue"]: item["state"] for item in closure["issues"]}
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []
    missing: list[str] = []

    def add(item: Node) -> Node:
        return nodes.setdefault(item["id"], item)

    def file_node(path: str, kind: str, **more: Any) -> Node | None:
        """A node whose digest comes from the bytes at this commit, not from the claim file."""
        try:
            found = sha256(read(path))
        except KeyError:
            missing.append(path)
            return None
        return add(node(f"{kind}:{path}", kind, commit, found, author=_AUTHOR, **more))

    def pin(relation: str, source: Node, target: Node, recorded: str) -> None:
        """Keep the digest that Core recorded, so a file edited since then shows as stale."""
        link = edge(relation, source, target)
        link["to_digest"] = f"sha256:{recorded}"
        edges.append(link)

    for claim in registry["claims"]:
        record = records.get(claim["id"])
        about = scope(
            f"core:{claim['id']}",
            commit,
            claim["id"],
            _PROPERTY[claim["kind"]],
            "forall",
            {"input": None},
        )
        statement = add(
            node(
                claim["id"],
                "proposition",
                commit,
                sha256(canonical(claim)),
                author=_AUTHOR,
                scope=about,
                limitations=claim["limitations"],
            )
        )
        for text in claim["assumptions"]:
            digest = sha256(text.encode())
            edges.append(
                edge(
                    "depends_on",
                    statement,
                    add(
                        node(
                            f"assumption:{digest[7:39]}",
                            "assumption",
                            commit,
                            digest,
                            author=_AUTHOR,
                        )
                    ),
                )
            )
        source = add(
            node(
                f"source:{claim['source']['edition']}:{claim['source']['section']}"
                f":{claim['source']['equation']}",
                "research_source",
                claim["source"]["version"],
                sha256(canonical(claim["source"])),
                author=_AUTHOR,
                method="statement",
                scope=about,
            )
        )
        edges.append(edge("supports", source, statement))
        code = []
        for item in record["implementation"] if record else ():
            found = file_node(item["path"], "implementation")
            if found:
                code.append((found, item["sha256"]))
        for key in claim["evidence_ids"]:
            shown = _evidence(key, evidence[key], details.get(key), about, commit, read, missing)
            if shown is None:
                continue
            nodes[shown["id"]] = shown
            edges.append(edge("supports", shown, statement))
            if shown["kind"] == "observation":
                for found, recorded in code:
                    pin("depends_on", shown, found, recorded)
                if record:
                    path = record["specification"]["path"]
                    document = file_node(path, "specification", method="specification", scope=about)
                    if document:
                        pin("depends_on", shown, document, record["specification"]["sha256"])
    account = {
        "commit": commit,
        "inputs": {path: sha256(read(path)) for path in FILES},
        "claims": len(registry["claims"]),
        "reviews_recorded": sum(
            bool(item["independent_review"]["artifact_ids"]) for item in registry["claims"]
        ),
        "issue_states": {
            item["id"]: issues.get(item["responsible_issue"], "not_listed")
            for item in registry["claims"]
        },
        "closure_revision": closure["main_revision"],
        "closure_is_current": closure["main_revision"] == commit,
        "missing_files": sorted(set(missing)),
    }
    return Graph(nodes.values(), edges), account


def _evidence(
    key: str,
    item: dict[str, Any],
    detail: dict[str, Any] | None,
    about: Scope,
    commit: str,
    read: Callable[[str], bytes],
    missing: list[str],
) -> Node | None:
    path = item["path"].partition("::")[0]
    try:
        digest = sha256(read(path))
    except KeyError:
        missing.append(path)
        return None
    shared = {"author": _AUTHOR, "limitations": [item["scope"]]}
    name = f"evidence:{key}:{about['predicate']}"
    if item["kind"] == "specification":
        return node(
            name, "specification", commit, digest, method="specification", scope=about, **shared
        )
    if item["kind"] != "unit-test":
        raise ContractError("unknown_evidence_kind")
    run = detail["execution"] if detail else None
    passed = bool(
        run and run["outcome"] == "successful" and detail and f"sha256:{detail['sha256']}" == digest
    )
    cases = {
        **about,
        "quantifier": "cases",
        "parameters": [{"name": "input", "values": [f"case:{key}"]}],
    }
    return node(
        name,
        "observation",
        commit,
        digest,
        method="test",
        scope=cases,
        outcome="PASS" if passed else None,
        **shared,
    )
