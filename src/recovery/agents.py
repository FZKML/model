"""Keep historical submissions apart. Nothing here merges two agents or assigns a wave.

A label such as "Agent 02" is what a file said about itself. It is an identity only together with its
namespace, and it stays a claim until one immutable original backs it.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError

DISTINCT = ("Agent 02", "Agent 03", "Gemini", "Perplexity")


@dataclass(frozen=True)
class Submission:
    """One historical submission as recorded. ``wave`` is quoted from the original, or None."""

    namespace: str
    agent: str
    revision: str
    digest: str
    assets: frozenset[str] = frozenset()
    wave: str | None = None


@dataclass(frozen=True, order=True)
class Revision:
    namespace: str
    agent: str
    revision: str


@dataclass(frozen=True)
class Supersession:
    before: Revision
    before_digest: str
    after: Revision
    after_digest: str


def _family(label: str) -> str:
    """The same label in another spelling: "agent-2" and "Agent 02". Used to ask, never to merge."""
    words = re.findall(r"[a-z]+|[0-9]+", unicodedata.normalize("NFKC", label).casefold())
    return " ".join((word.lstrip("0") or "0") if word.isdigit() else word for word in words)


def reconcile_agents(
    submissions: Iterable[Submission], claimed_same: Iterable[tuple[str, str, str]] = (), *,
    expected: Iterable[Revision] | None = None, supersessions: Iterable[Supersession] = (),
) -> dict[str, Any]:
    """One entry for each (namespace, label), with every open question about it.

    ``claimed_same`` holds (namespace, label, label) from someone who says two labels mean one agent. The
    claim is recorded as a question and changes nothing.
    """
    found: dict[tuple[str, str], set[Submission]] = defaultdict(set)
    for item in submissions:
        if not item.namespace or not item.agent.strip() or not item.revision or not item.digest:
            raise ContractError("incomplete_submission")
        found[item.namespace, item.agent].add(item)
    questions: set[tuple[str, ...]] = set()
    agents = []
    for (namespace, label), items in sorted(found.items()):
        waves = {item.wave for item in items if item.wave is not None}
        for revision in {item.revision for item in items}:
            if len({item.digest for item in items if item.revision == revision}) > 1:
                questions.add(("revision_conflict", namespace, label, revision))
        if len(waves) > 1:
            questions.add(("wave_conflict", namespace, label))
        agents.append({
            "namespace": namespace, "agent": label,
            "submissions": [
                {"revision": revision, "digest": digest}
                for revision, digest in sorted({(item.revision, item.digest) for item in items})
            ],
            # Only what the original says. A missing wave is not worked out from order or date.
            "wave": waves.pop() if len(waves) == 1 else None,
            "wave_status": "conflicting" if waves else "stated" if any(i.wave for i in items) else "not_stated",
        })
    keys = sorted(found)
    for at, left in enumerate(keys):
        for right in keys[at + 1:]:
            if left[0] == right[0] and _family(left[1]) == _family(right[1]):
                questions.add(("similar_label", left[0], left[1], right[1]))
            if left[0] != right[0] and _family(left[1]) == _family(right[1]):
                questions.add(("label_in_another_namespace", *left, *right))
            if _content(found[left]) & _content(found[right]):
                # Equal content under two names. It says nothing about who copied whom.
                questions.add(("shared_content", *left, *right))
    for namespace, one, other in claimed_same:
        if (namespace, one) not in found or (namespace, other) not in found:
            raise ContractError("unknown_agent")
        if one == other:
            continue
        code = "distinct_agents_claimed_same" if _named(one) != _named(other) else "claimed_same"
        questions.add((code, namespace, *sorted((one, other))))
    report: dict[str, Any] = {
        "agents": agents,
        "not_found": [name for name in DISTINCT if not any(_named(agent) == name for _, agent in keys)],
    }
    proposed = set(supersessions)
    if expected is not None or proposed:
        revisions: dict[Revision, set[str]] = defaultdict(set)
        for entries in found.values():
            for entry in entries:
                revisions[Revision(entry.namespace, entry.agent, entry.revision)].add(entry.digest)
        report["revision_inventory"] = _revision_inventory(revisions, set(expected or ()), proposed, questions)
    report["questions"] = [{"code": code, "about": list(about)} for code, *about in sorted(questions)]
    return report


def _parts(key: Revision) -> tuple[str, str, str]:
    return key.namespace, key.agent, key.revision


def _revision_inventory(
    found: dict[Revision, set[str]], expected: set[Revision], proposed: set[Supersession], questions: set[tuple[str, ...]],
) -> list[dict[str, Any]]:
    mentioned = expected | {key for link in proposed for key in (link.before, link.after)}
    if any(not all(part.strip() for part in _parts(key)) for key in mentioned):
        raise ContractError("incomplete_submission")
    related: dict[Revision, set[Revision]] = defaultdict(set)
    accepted: list[tuple[Revision, Revision]] = []
    unresolved: set[Revision] = set()
    for link in proposed:
        before, after = link.before, link.after
        if _parts(before)[:2] != _parts(after)[:2]:
            questions.add(("supersession_cross_agent", *_parts(before), *_parts(after)))
            continue
        related[before].add(after)
        related[after].add(before)
        digests = (link.before_digest, link.after_digest)
        if (before == after or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", digest) for digest in digests)
                or found.get(before) != {link.before_digest} or found.get(after) != {link.after_digest}):
            questions.add(("supersession_unresolved", *_parts(before), *_parts(after)))
            unresolved.update((before, after))
        else:
            accepted.append((before, after))
    counts = (Counter(before for before, _ in accepted), Counter(after for _, after in accepted))
    for key in {key for count in counts for key in count if count[key] > 1}:
        questions.add(("supersession_conflict", *_parts(key)))
        unresolved.add(key)
    successors = dict(accepted)
    visited: set[Revision] = set()
    for start in sorted(successors.keys() - unresolved):
        path: set[Revision] = set()
        current = start
        while current in successors and current not in visited and current not in unresolved:
            if current in path:
                questions.add(("supersession_cycle", *_parts(start)))
                unresolved.update(path)
                break
            path.add(current)
            current = successors[current]
        visited.update(path)
    todo = list(unresolved)
    while todo:
        linked = related[todo.pop()] - unresolved
        unresolved.update(linked)
        todo.extend(linked)
    inventory = []
    for key in sorted(found.keys() | mentioned):
        digests = sorted(found.get(key, ()))
        taken = successors.get(key) if key not in unresolved else None
        if not digests:
            state = "missing"
        elif len(digests) > 1:
            state = "contested"
        elif key in unresolved:
            state = "unresolved"
        else:
            state = "superseded" if taken is not None else "present"
        inventory.append({"namespace": key.namespace, "agent": key.agent, "revision": key.revision, "state": state,
                          "digests": digests, "superseded_by": taken.revision if taken is not None else None})
    return inventory


def _content(items: set[Submission]) -> set[str]:
    return {item.digest for item in items} | {asset for item in items for asset in item.assets}


def _named(label: str) -> str | None:
    """Which of the four known submitters a label belongs to: "Gemini 01" is Gemini."""
    words = _family(label).split()
    return next(
        (name for name in DISTINCT if words[: len(_family(name).split())] == _family(name).split()), None
    )
