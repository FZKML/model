"""One closed document of works, versions, notices, studies and links to code."""

from collections.abc import Iterable
from typing import Any

from fzkml_common import ContractError, validate

from . import scope

Item = dict[str, Any]

_FATAL = {"retraction": "source_withdrawn", "withdrawal": "source_withdrawn"}
_NOTICES = {**_FATAL, "correction": "source_corrected", "expression_of_concern": "source_contested",
            "superseded": "source_superseded"}
NEWEST = "1.4.0"
_SCHEMAS = {v: f"literature/catalogue-{v}.json" for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", NEWEST)}
_NON_STUDY_SOURCES = {"generated_explanation", "technical_specification", "vendor_claim"}


class Catalogue:
    """Validated records with every reference resolved."""

    def __init__(self, payload: Item) -> None:
        stated = payload.get("schema_version") if isinstance(payload, dict) else None
        # An unlisted version is checked against the newest schema, which refuses it.
        validate(payload, _SCHEMAS.get(str(stated), _SCHEMAS[NEWEST]))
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
            if item["source_class"] == "technical_specification" and item["artifact_digest"] is None:
                raise ContractError("edition_not_pinned")
            known = {entry["id"] for entry in item["assumptions"]}
            ids = [entry["id"] for entry in item["results"]]
            if len(set(ids)) != len(ids) or len(known) != len(item["assumptions"]):
                raise ContractError("duplicate_id", "version")
            for entry in item["assumptions"]:
                if "condition" in entry:
                    scope.check(entry["condition"])
            if any(not set(entry["assumptions"]) <= known for entry in item["results"]):
                raise ContractError("unknown_assumption")
        for item in self.versions.values():
            for cited in item["cites"]:
                self.result(cited["version"], cited["result"])
        for item in [*self.studies.values(), *self.links.values()]:
            self.result(item["version"], item["result"])
        for item in self.studies.values():
            self.result(item["reported_in"], item.get("reported_result"))
        for item in self.notices.values():
            if ("superseded_by" in item) != (item["type"] == "superseded"):
                raise ContractError("replacement_mismatch")
            if "superseded_by" in item:
                self.result(item["superseded_by"], None)
                if item["superseded_by"] == item["version"]:
                    raise ContractError("replacement_mismatch")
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

    def conditions(self, version: str, result: str) -> list[Item]:
        found = self.result(version, result)
        assert found is not None
        return [
            entry["condition"]
            for entry in self.versions[version]["assumptions"]
            if entry["id"] in found["assumptions"] and "condition" in entry
        ]

    def withdrawn(self, version: str) -> bool:
        return any(n["version"] == version and n["type"] in _FATAL for n in self.notices.values())

    def disputes(self, version: str, result: str) -> list[Item]:
        """Who says otherwise. ``separate`` means that the stated conditions cannot both hold."""
        rows = []
        for key, item in sorted(self.versions.items()):
            if item["source_class"] == "generated_explanation":
                continue
            for cited in item["cites"]:
                if (cited["use"], cited["version"], cited["result"]) != ("disputes", version, result):
                    continue
                theirs = [entry["condition"] for entry in item["assumptions"] if "condition" in entry]
                rows.append({
                    "by": key,
                    "standing": not self.withdrawn(key),
                    "scope": scope.overlap(self.conditions(version, result), theirs),
                })
        return rows

    def related(self, version: str) -> list[str]:
        """Other versions of the same work. Related, but never interchangeable."""
        work = self.versions[version]["work"]
        return sorted(
            key for key, item in self.versions.items() if item["work"] == work and key != version
        )

    def downstream(self, version: str) -> dict[str, list[str]]:
        """Everything to look at again when something happens to a version.

        That is what relies on it, other versions of the same work, results it disputes, and
        results whose replication it reports, each followed further.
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
                cited["version"] for cited in self.versions[current]["cites"]
                if cited["use"] == "disputes"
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
        if any(row["standing"] and row["scope"] != "separate" for row in catalogue.disputes(key, name)):
            reasons.add("result_disputed" if own else "relies_on_disputed")
        if weakness := unshown(catalogue, key, name):
            reasons.add(weakness if own else "relies_on_unshown")
        for kind, outcome in replication(catalogue, key, name).items():
            if outcome in ("failed", "mixed"):
                reasons.add(f"{kind}_failed" if own else f"relies_on_failed_{kind}")
        todo += [
            (cited["version"], cited["result"], False)
            for cited in item["cites"]
            if cited["use"] == "relies_on"
        ]
    return sorted(reasons)


def unshown(catalogue: Catalogue, version: str, result: str) -> str | None:
    """Why the source, as recorded, does not show its own result. Older catalogues do not say."""
    item, found = catalogue.versions[version], catalogue.result(version, result)
    assert found is not None
    if item["source_class"] == "generated_explanation":
        # Fluent text about a proof is not the proof, whatever nature somebody recorded for it.
        return "generated_explanation_only"
    nature = found.get("nature")
    if nature in ("assertion", "conjecture"):
        return f"result_only_{'asserted' if nature == 'assertion' else 'conjectured'}"
    if nature == "machine_checked_theorem" and item["artifact_digest"] is None:
        return "proof_artifact_missing"
    if nature == "measurement" and "confirmed" not in replication(catalogue, version, result).values():
        return "measurement_not_repeated"
    return None


def _revised(catalogue: Catalogue, version: str, result: str) -> bool:
    """A later version drops or restates this result, or changes an assumption under it."""
    old = catalogue.versions[version]

    def content(item: Item) -> Any:
        found = catalogue.result(item["id"], result)
        assert found is not None
        assumptions = {entry["id"]: entry for entry in item["assumptions"]}
        conditions = tuple((key, assumptions[key]["text"], _condition(assumptions[key].get("condition")))
                           for key in sorted(found["assumptions"]))
        return found["text"], found.get("nature"), found.get("field"), conditions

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


def _condition(value: Item | None) -> tuple[str, str, tuple[str, ...]] | None:
    if value is None:
        return None
    return value["quantity"], value["relation"], tuple(sorted(value["values"]))


def _current_study(catalogue: Catalogue, study: Item, report: Item) -> bool:
    original = catalogue.versions[study["version"]]
    if report["source_class"] in _NON_STUDY_SOURCES:
        return False
    if report["artifact_digest"] is not None and report["artifact_digest"] == original["artifact_digest"]:
        return False
    if "reported_result" not in study:
        return not catalogue.withdrawn(report["id"])
    reported = study["reported_result"]
    if (study["original_artifact"], study["report_artifact"]) != (
        original["artifact_digest"], report["artifact_digest"],
    ):
        return False
    if report["date"] < original["date"] and not original["date"].startswith(report["date"]):
        return False
    finding = catalogue.result(report["id"], reported)
    assert finding is not None
    if finding["nature"] not in ("measurement", "machine_checked_theorem"):
        return False
    if any(notice["version"] == report["id"] and (not notice["results"] or reported in notice["results"])
           for notice in catalogue.notices.values()) or _revised(catalogue, report["id"], reported):
        return False
    our_scope = {_condition(value) for value in catalogue.conditions(study["version"], study["result"])}
    report_scope = {_condition(value) for value in catalogue.conditions(report["id"], reported)}
    return our_scope == report_scope


def replication(catalogue: Catalogue, version: str, result: str) -> dict[str, str]:
    """Summarize current independent study records, keeping contrary outcomes."""
    original = _people(catalogue.versions[version]["authors"])
    state = {}
    for kind in ("reproduction", "replication"):
        outcomes, unavailable, related = set(), False, False
        for study in catalogue.studies.values():
            if (study["version"], study["result"], study["kind"]) != (version, result, kind):
                continue
            report = catalogue.versions[study["reported_in"]]
            if not _current_study(catalogue, study, report):
                unavailable = True
            elif original & _people(report["authors"]):
                related = True
            else:
                outcomes.add(study["outcome"])
        if outcomes:
            state[kind] = outcomes.pop() if len(outcomes) == 1 else "mixed"
        elif unavailable and catalogue.payload["schema_version"] in ("1.3.0", "1.4.0"):
            state[kind] = "unavailable"
        elif unavailable or related:
            state[kind] = "not_independent"
        else:
            state[kind] = "none"
    return state
