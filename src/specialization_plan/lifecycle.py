"""Follow items, splits, studies and adapters through a withdrawal, on invented records (#171).

The state is only what the list of events says, so anyone can play it again. Nothing leaves the list: a withdrawal
cannot be undone here, and a withdrawn content cannot come back under another name.
"""

import copy
from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, canonical, sha256, validate

from .manifests import adapter_problems, items_digest, study_digest
from .split import Item, alike, compile_split, invalidated
from .study import gaps

BASELINE = "frozen_baseline"


class Lifecycle:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.head = sha256(b"")
        self._items: dict[str, dict[str, Item]] = {}  # Manifest digest to its items.
        self._splits: dict[str, Mapping[str, Any]] = {}
        self._studies: dict[str, Mapping[str, Any]] = {}
        self._adapters: dict[str, Mapping[str, Any]] = {}
        self._retired: set[str] = set()
        self._withdrawn: dict[str, list[str]] = {}  # Content digest to its sketch.
        self._sources: set[str] = set()
        self._fallen: set[str] = set()

    @classmethod
    def replay(cls, events: Iterable[Mapping[str, Any]]) -> "Lifecycle":
        found = cls()
        for event in events:
            found.apply(event)
        return found

    def apply(self, event: Mapping[str, Any]) -> None:
        """Take one event in full or not at all."""
        if not isinstance(event, Mapping) or set(event) != {"event", "body"}:
            raise ContractError("unknown_event")
        kind, body = event["event"], event["body"]
        steps = {"items": self._add_items, "split": self._add_split, "study": self._add_study, "adapter": self._add_adapter,
                 "compose": self._compose, "retire": self._retire, "withdraw": self._withdraw}
        if not isinstance(kind, str) or kind not in steps:
            raise ContractError("unknown_event")
        if kind == "items":
            if not isinstance(body, list) or any(not isinstance(item, Mapping) for item in body):
                raise ContractError("invalid_lifecycle_body")
        elif not isinstance(body, Mapping):
            raise ContractError("invalid_lifecycle_body")
        stored = copy.deepcopy(dict(event))
        head = sha256(canonical([self.head, stored]))
        steps[kind](copy.deepcopy(body))
        self.events.append(stored)
        self.head = head

    def _add_items(self, items: list[Item]) -> None:
        if any(self._taken_back(item, self._sources, self._withdrawn) for item in items):
            raise ContractError("content_withdrawn")
        if len({item["id"] for item in items}) != len(items):
            raise ContractError("item_repeated")
        self._items[items_digest(items)] = {item["id"]: item for item in items}

    def _add_split(self, split: Mapping[str, Any]) -> None:
        identifier = split["items_sha256"]
        items = self._standing(identifier, self._items)
        existing = self._splits.get(identifier)
        if existing is not None:
            if split != existing:
                raise ContractError("split_already_pinned")
            return
        groups = split.get("families")
        artifacts = {row["item"]: row["source_artifact"] for row in groups or ()}
        expected = compile_split(
            items.values(), exposed=(), cutoff=split["cutoff"], now=split["decided_at"], until=split["until"], seed=split["seed"],
            families=None if groups is None else {row["item"]: row["family"] for row in groups},
            source_artifacts=artifacts if artifacts and all(artifacts.values()) else None,
        )
        expected_exclusions = {row["id"]: set(row["reasons"]) for row in expected["excluded"]}
        exclusions = {row["id"]: set(row["reasons"]) for row in split["excluded"]}
        assigned = [name for part in ("train", "validation", "test") for name in split[part]]
        unexplained_exclusion = any(
            not reasons or reasons - expected_exclusions.get(name, set()) - {"exposed_task"}
            for name, reasons in exclusions.items()
        )
        if (
            split["custody_check"] != "NOT_OBTAINED"
            or split["schema_version"] != expected["schema_version"]
            or groups != expected.get("families")
            or len(exclusions) != len(split["excluded"])
            or len(set(assigned)) != len(assigned)
            or set(assigned) & exclusions.keys()
            or set(assigned) | exclusions.keys() != items.keys()
            or any(set(split[part]) - set(expected[part]) for part in ("train", "validation", "test"))
            or any(not reasons <= exclusions.get(name, set()) for name, reasons in expected_exclusions.items())
            or unexplained_exclusion
        ):
            raise ContractError("split_assignment_invalid")
        self._splits[identifier] = split

    def _add_study(self, study: Mapping[str, Any]) -> None:
        split = self._standing(study["split"], self._splits)
        # Permissions stay open in every plan. Anything else has to be settled before an adapter can refer to it.
        if any(not gap.endswith("_not_obtained") for gap in gaps(study, split)):
            raise ContractError("study_incomplete")
        self._studies[study_digest(study)] = study

    def _add_adapter(self, adapter: Mapping[str, Any]) -> None:
        if adapter["name"] in self._adapters:
            raise ContractError("adapter_repeated")
        study = self._standing(adapter["study_sha256"], self._studies)
        if adapter["parent"] is not None:
            parent = self._standing(adapter["parent"], self._adapters)
            if not self._compatible(adapter, parent):
                raise ContractError("incompatible_adapter_parent")
        items = self._items[study["split"]]
        if adapter_problems(adapter, study, self._splits[study["split"]], items.values()):
            raise ContractError("adapter_not_as_planned")
        self._adapters[adapter["name"]] = adapter

    @staticmethod
    def _compatible(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return all(left[pin] == right[pin] for pin in ("base", "tokenizer", "runtime", "arm", "rank", "target_modules"))

    @staticmethod
    def _parents(adapter: Mapping[str, Any]) -> tuple[str, ...]:
        if "components" in adapter:
            return tuple(adapter["components"])
        return () if adapter["parent"] is None else (adapter["parent"],)

    def _descendants(self, lost: set[str]) -> set[str]:
        while more := {name for name, adapter in self._adapters.items() if lost.intersection(self._parents(adapter))} - lost:
            lost |= more
        return lost

    def _compose(self, body: Mapping[str, Any]) -> None:
        validate(dict(body), "specialization/composition-1.0.0.json")
        name, components = body["name"], body["components"]
        if name in self._adapters:
            raise ContractError("adapter_repeated")
        parents = [self._standing(component, self._adapters) for component in components]
        model = parents[0]
        if any(not self._compatible(model, other) for other in parents[1:]):
            raise ContractError("incompatible_adapter_parent")
        artifact = {**body, "builds": [parent["build_sha256"] for parent in parents]}
        self._adapters[name] = {**model, **artifact, "build_sha256": sha256(canonical(artifact))}

    def _retire(self, body: Mapping[str, Any]) -> None:
        if set(body) != {"name"} or not isinstance(body["name"], str):
            raise ContractError("invalid_retirement")
        name = body["name"]
        if name not in self._adapters:
            raise ContractError("unknown_manifest")
        if name in self._retired:
            raise ContractError("adapter_already_retired")
        self._retired |= self._descendants({name})

    def _standing(self, key: Any, where: Mapping[str, Any]) -> Any:
        if key not in where:
            raise ContractError("unknown_manifest")
        if key in self._fallen:
            raise ContractError("manifest_invalidated")
        if where is self._adapters and key in self._retired:
            raise ContractError("adapter_retired")
        return where[key]

    def _withdraw(self, body: Mapping[str, Any]) -> None:
        """Take back sources. Everything that holds or saw one of their items falls, in every manifest."""
        values = body.get("sources")
        if (set(body) != {"sources"} or not isinstance(values, list)
                or any(not isinstance(source, str) for source in values)):
            raise ContractError("invalid_withdrawal")
        sources = set(values)
        known = {item["source"] for items in self._items.values() for item in items.values()}
        if not sources or not sources <= known:
            raise ContractError("unknown_source")
        contents: dict[str, list[str]] = {}
        fallen: set[str] = set()
        while True:
            # A child of a copy can itself have copies elsewhere, so go on until nothing more falls.
            found: dict[str, list[str]] = {}
            for digest, items in self._items.items():
                gone = [name for name, item in items.items() if self._taken_back(item, sources, contents)]
                if gone:
                    fallen.add(digest)
                    hit = invalidated(gone, items.values(), {})["items"]
                    found |= {items[name]["content_sha256"]: list(items[name]["sketch"]) for name in hit}
            if found.keys() <= contents.keys():
                break
            contents |= found
        fallen |= {digest for digest, study in self._studies.items() if study["split"] in fallen}
        # An adapter of the same study that did not see the content falls too: its manifest rests on a split that fell.
        lost = {name for name, adapter in self._adapters.items() if adapter["study_sha256"] in fallen}
        self._withdrawn |= contents
        self._sources |= sources
        self._fallen |= fallen | self._descendants(lost)

    @staticmethod
    def _taken_back(item: Item, sources: set[str], contents: Mapping[str, list[str]]) -> bool:
        """Its source, its content or most of its words were withdrawn, whatever the item is called."""
        return item["source"] in sources or item["content_sha256"] in contents or any(
            alike(item["sketch"], marks) for marks in contents.values()
        )

    def standing(self) -> dict[str, dict[str, str]]:
        """Each manifest with its state."""
        groups = {"items": self._items, "splits": self._splits, "studies": self._studies, "adapters": self._adapters}
        return {
            group: {name: "invalidated" if name in self._fallen else "retired" if name in self._retired else "planned"
                    for name in sorted(found)} for group, found in groups.items()
        }

    def route(self, name: str) -> dict[str, Any]:
        """Which model would answer. **Always the frozen baseline**: only the ledger of #43 can let an adapter in."""
        if name not in self._adapters:
            raise ContractError("unknown_manifest")
        reasons = ["not_qualified", "synthetic"]
        if name in self._retired:
            reasons.insert(0, "adapter_retired")
        if name in self._fallen:
            reasons.insert(0, "data_withdrawn")
        return {"use": BASELINE, "reasons": reasons}
