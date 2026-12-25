"""One closed document of works, versions, notices, studies and links to code."""

from collections.abc import Iterable
from typing import Any

from fzkml_common import ContractError, validate

Item = dict[str, Any]

_FATAL = {"retraction": "source_withdrawn", "withdrawal": "source_withdrawn"}
_NOTICES = {**_FATAL, "correction": "source_corrected", "expression_of_concern": "source_contested"}


class Catalogue:
    """Validated records with every reference resolved."""

    def __init__(self, payload: Item) -> None:
        validate(payload, "literature/catalogue-1.0.0.json")
        self.payload = payload
        self.versions = self._index("versions")
        self.links = self._index("links")
        self.studies = self._index("studies")
        self.notices = self._index("notices")
        works = self._index("works")
        for item in self.versions.values():
            if item["work"] not in works:
                raise ContractError("unknown_work")
            if item["source_class"] == "peer_reviewed" and (
                item["venue"] is None or item["review_statement"] is None
            ):
                # A journal's name on a page is not a review. Say where the venue states it.
                raise ContractError("review_not_shown")
            known = {entry["id"] for entry in item["assumptions"]}
            ids = [entry["id"] for entry in item["results"]]
            if len(set(ids)) != len(ids) or len(known) != len(item["assumptions"]):
                raise ContractError("duplicate_id", "version")
            if any(not set(entry["assumptions"]) <= known for entry in item["results"]):
                raise ContractError("unknown_assumption")
        for item in self.versions.values():
            for cited in item["cites"]:
                self.result(cited["version"], cited["result"])
        for item in [*self.studies.values(), *self.links.values()]:
            self.result(item["version"], item["result"])
        for item in self.studies.values():
            if item["reported_in"] not in self.versions:
                raise ContractError("unknown_version")
        for item in self.notices.values():
            for result in item["results"] or [None]:
                self.result(item["version"], result)

    def _index(self, name: str) -> dict[str, Item]:
        found = {item["id"]: item for item in self.payload[name]}
        if len(found) != len(self.payload[name]):
            raise ContractError("duplicate_id", name)
        return found

    def result(self, version: str, result: str | None) -> Item | None:
        if version not in self.versions:
            raise ContractError("unknown_version")
        for item in self.versions[version]["results"]:
            if item["id"] == result:
                return dict(item)
        if result is not None:
            raise ContractError("unknown_result")
        return None

    def related(self, version: str) -> list[str]:
        """Other versions of the same work. Related, but never interchangeable."""
        work = self.versions[version]["work"]
        return sorted(
            key for key, item in self.versions.items() if item["work"] == work and key != version
        )

    def downstream(self, version: str) -> dict[str, list[str]]:
        """Everything to look at again when something happens to a version.

        That is what relies on it, other versions of the same work, and results whose replication
        it reports, each followed further.
        """
        reached, todo = {version}, [version]
        while todo:
            current = todo.pop()
            more = set(self.related(current))
            more |= {
                key
                for key, item in self.versions.items()
                if any(
                    cited["use"] == "relies_on" and cited["version"] == current
                    for cited in item["cites"]
                )
            }
            more |= {
                item["version"] for item in self.studies.values() if item["reported_in"] == current
            }
            todo += more - reached
            reached |= more
        return {
            "versions": sorted(reached - {version}),
            "links": sorted(key for key, item in self.links.items() if item["version"] in reached),
        }


def standing(catalogue: Catalogue, version: str, result: str) -> list[str]:
    """Reasons this result cannot be leaned on now. Empty means none is recorded."""
    reasons: set[str] = set()
    seen: set[tuple[str, str]] = set()
    todo = [(version, result, True)]
    while todo:
        key, name, own = todo.pop()
        if (key, name) in seen:
            continue
        seen.add((key, name))
        for notice in catalogue.notices.values():
            if notice["version"] == key and (not notice["results"] or name in notice["results"]):
                reason = _NOTICES[notice["type"]]
                reasons.add(reason if own else "relies_on_" + reason.removeprefix("source_"))
        item = catalogue.versions[key]
        others = catalogue.related(key)
        if any(n["version"] in others and n["type"] in _FATAL for n in catalogue.notices.values()):
            # Another version of the work was pulled. Someone must check whether this one falls too.
            reasons.add("related_version_withdrawn")
        if _revised(catalogue, key, name):
            reasons.add("source_revised" if own else "relies_on_revised")
        for kind, outcome in replication(catalogue, key, name).items():
            if outcome in ("failed", "mixed"):
                reasons.add(f"{kind}_failed" if own else f"relies_on_failed_{kind}")
        todo += [
            (cited["version"], cited["result"], False)
            for cited in item["cites"]
            if cited["use"] == "relies_on"
        ]
    return sorted(reasons)


def _revised(catalogue: Catalogue, version: str, result: str) -> bool:
    """A later version drops or restates this result, or changes an assumption under it."""
    old = catalogue.versions[version]

    def content(item: Item) -> Any:
        found = catalogue.result(item["id"], result)
        assert found is not None
        texts = {entry["id"]: entry["text"] for entry in item["assumptions"]}
        return found["text"], sorted((key, texts[key]) for key in found["assumptions"])

    for key in catalogue.related(version):
        later = catalogue.versions[key]
        if later["sequence"] <= old["sequence"]:
            continue
        if result not in {entry["id"] for entry in later["results"]}:
            return True
        if content(later) != content(old):
            return True
    return False


def _people(authors: Iterable[Item]) -> set[str]:
    """Everything that could show two groups are the same people."""
    found = set()
    for author in authors:
        found.add("name:" + " ".join(author["name"].casefold().split()))
        if author["person"]:
            found.add("person:" + author["person"])
        found.add("group:" + author["affiliation"].casefold())
    return found


def replication(catalogue: Catalogue, version: str, result: str) -> dict[str, str]:
    """Reproduction reruns the same material. Replication collects new data.

    A study counts only if it shares no author or affiliation with the original, and if its
    own report still stands.
    """
    original = _people(catalogue.versions[version]["authors"])
    state = {}
    for kind in ("reproduction", "replication"):
        outcomes, ignored = set(), False
        for study in catalogue.studies.values():
            if (study["version"], study["result"], study["kind"]) != (version, result, kind):
                continue
            report = catalogue.versions[study["reported_in"]]
            void = any(
                item["version"] == report["id"] and item["type"] in _FATAL
                for item in catalogue.notices.values()
            )
            if void or original & _people(report["authors"]):
                ignored = True
            else:
                outcomes.add(study["outcome"])
        if not outcomes:
            state[kind] = "not_independent" if ignored else "none"
        else:
            state[kind] = outcomes.pop() if len(outcomes) == 1 else "mixed"
    return state
