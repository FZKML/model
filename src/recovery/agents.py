"""Keep historical submissions apart. Nothing here merges two agents or assigns a wave.

A label such as "Agent 02" is what a file said about itself. It is an identity only together with its
namespace, and it stays a claim until one immutable original backs it.
"""

import re
import unicodedata
from collections import defaultdict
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


def _family(label: str) -> str:
    """The same label in another spelling: "agent-2" and "Agent 02". Used to ask, never to merge."""
    words = re.findall(r"[a-z]+|[0-9]+", unicodedata.normalize("NFKC", label).casefold())
    return " ".join(str(int(word)) if word.isdigit() else word for word in words)


def reconcile_agents(
    submissions: Iterable[Submission], claimed_same: Iterable[tuple[str, str, str]] = ()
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
    return {
        "agents": agents,
        "not_found": [name for name in DISTINCT if not any(_named(agent) == name for _, agent in keys)],
        "questions": [{"code": code, "about": list(about)} for code, *about in sorted(questions)],
    }


def _content(items: set[Submission]) -> set[str]:
    return {item.digest for item in items} | {asset for item in items for asset in item.assets}


def _named(label: str) -> str | None:
    """Which of the four known submitters a label belongs to: "Gemini 01" is Gemini."""
    words = _family(label).split()
    return next(
        (name for name in DISTINCT if words[: len(_family(name).split())] == _family(name).split()), None
    )
