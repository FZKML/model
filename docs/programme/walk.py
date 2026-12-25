"""Walk one Core question and one OS question from source to verdict, then change an input (#1).

It needs every module of the programme, which are still on separate branches, so the ordinary test
run does not load it. docs/programme/README.md has the commands. Everything in it is synthetic.
"""

import json
from collections.abc import Callable
from typing import Any

from claim_graph import Graph, edge, node, scope  # type: ignore[import-not-found]
from claim_graph.assess import assess  # type: ignore[import-not-found]
from fzkml_common import ContractError, canonical, sha256
from gen.machine import KERNEL, MEASURED, emulator, physical  # type: ignore[import-not-found]
from gen.machine import seal as machine_record
from os_assurance.boot import applies_to, classify  # type: ignore[import-not-found]
from retrieval_support import Desk  # type: ignore[import-not-found]
from rights_support import EXTRA, RightsWorld  # type: ignore[import-not-found]
from support import NOW, digest
from trust_support import T0, T1
from verdict_support import VerdictWorld
from verifier import Verifier

CORE, OS = "example.invalid/synthetic/core", "example.invalid/synthetic/os"
FILES = {
    CORE: {
        "Cargo.toml": '[package]\nname = "calc"\n',
        "src/lib.rs": "/// Adds with a carry check.\npub fn checked_sum(a: u64, b: u64) -> Option<u64> {\n    a.checked_add(b)\n}\n",
        "specs/overflow.md": "# Overflow\n\n## Rule\n\nAn addition that overflows must be refused.\n",
    },
    OS: {
        "Cargo.toml": '[package]\nname = "kernel"\n',
        "docs/boot.md": "# Boot\n\n## Milestones\n\nThe kernel prints its banner after the loader hands over.\n",
    },
}


EXTRA.pop("kin")  # Two test helpers use this key name for different people.


class World(VerdictWorld, RightsWorld):  # type: ignore[misc]
    """Rights, review and verdicts over one governance store."""


class Programme(Desk):  # type: ignore[misc]
    """The retrieval desk, moved onto the shared world."""

    def __init__(self) -> None:
        import retrieval_support

        original, retrieval_support.RightsWorld = retrieval_support.RightsWorld, World
        try:
            super().__init__(FILES)
        finally:
            retrieval_support.RightsWorld = original
        self.packs: dict[str, tuple[Any, Any]] = {}
        old = self.world.verifier
        self.world.verifier = Verifier(old.authority, old.register, old.principal.id, self.standing)
        for name in FILES:
            self.allow(name)

    def standing(self, digest: str, now: str) -> None:
        """An artifact that is a context pack holds only while it could still be exported."""
        if digest in self.packs:
            access, pack = self.packs[digest]
            self.service.export(access, pack, "local_model", now)

    def answer(self, question: str, repository: str) -> Any:
        """Intake, index and context: a pack of cited passages."""
        access = self.access()
        pack = self.ask(access, question, revisions={repository: "main"})
        self.service.export(access, pack, "local_model", T1)
        self.packs[sha256(canonical(pack))] = (access, pack)
        return pack

    def judge(self, artifacts: list[Any], requirement: str, environment: str, wanted: str | None = None) -> Any:
        """Independent verification of one requirement, after an independent review."""
        world, data = self.world, {sha256(canonical(item)): canonical(item) for item in artifacts}
        world.policy = world.set_policy(requirements=[
            {"id": requirement, "environment": wanted or environment, "max_age_seconds": 86400}])
        evidence = [world.evidence(requirement, environment=environment, artifacts=[
            {"name": f"input-{index}", "digest": key, "bytes": len(value)} for index, (key, value) in enumerate(sorted(data.items()))])]
        return world.judge(evidence, artifacts=data)

    def stands(self, verdict: Any) -> str:
        try:
            self.world.verifier.require_pass(verdict, current_commit=verdict["payload"]["subject"]["commit"], now=T1)
        except ContractError as error:
            return error.code
        return "stands"


def outcome(record: Any) -> tuple[str, list[str]]:
    decision = record["envelope"]["decision"]
    return decision["outcome"], decision["reasons"]


def refusal(call: Callable[..., Any], *arguments: Any, **options: Any) -> str:
    try:
        call(*arguments, **options)
    except ContractError as error:
        return error.code
    return "allowed"


def proposal(pack: Any) -> Any:
    """A claim built only from cited passages and a run. It proposes, and decides nothing."""
    by_path = {item["citation"]["path"]: item for item in pack["payload"]["passages"]}
    about = scope("synthetic:adder", "r1", "overflow_is_refused", "arithmetic", "cases", {"x": [1, 2]})

    def make(name: str, kind: str, content: str, **more: Any) -> Any:
        return node(f"synthetic:{name}", kind, "r1", content, author="worker:agent", **more)

    text = make("spec", "specification", sha256(by_path["specs/overflow.md"]["text"].encode()), method="specification",
                scope=scope("synthetic:adder", "r1", "overflow_is_refused", "definition", "cases", {"x": [1, 2]}))
    code = make("code", "implementation", sha256(by_path["src/lib.rs"]["text"].encode()))
    run = make("run", "observation", digest("7"), method="test", outcome="PASS", scope=about)
    claim = make("claim", "proposition", digest("8"), scope=about, limitations=["Two inputs only."])
    return Graph([text, code, run, claim], [
        edge("supports", run, claim), edge("depends_on", run, code), edge("depends_on", code, text)])


def core_walk() -> dict[str, Any]:
    desk = Programme()
    pack = desk.answer("Which addition rule applies to overflow in checked_sum?", CORE)
    graph = proposal(pack)
    claim = "synthetic:claim"
    found = assess(graph, claim, T1, desk.world.store.is_revoked, lambda author: "org-w")
    verdict = desk.judge([pack, graph.payload], "overflow_refused", "hosted")
    before = desk.stands(verdict)
    access = desk.packs[sha256(canonical(pack))][0]
    desk.withdraw(CORE, "specs/overflow.md")
    moved = Programme()
    old = moved.answer("Which addition rule applies to overflow in checked_sum?", CORE)
    relied = moved.judge([old], "overflow_refused", "hosted")
    unmoved = moved.stands(relied)
    moved.refs.observe(CORE, "main", "f" * 40, {moved.corpus.commits[CORE]})
    held = moved.packs[sha256(canonical(old))][0]
    return {
        "verdict_before_main_moves": unmoved,
        "citation_after_main_moves": refusal(moved.service.export, held, old, "local_model", T1),
        "verdict_after_main_moves": moved.stands(relied),
        "cited": sorted(item["citation"]["path"] for item in pack["payload"]["passages"]),
        "claim_supported": found.supported,
        "verdict": outcome(verdict)[0], "verdict_before": before,
        "citation_after_withdrawal": refusal(desk.service.export, access, pack, "local_model", T1),
        "verdict_after_withdrawal": desk.stands(verdict),
        "new_answer_after_withdrawal": [
            item["citation"]["path"] for item in desk.ask(desk.access(), "Which addition rule applies to overflow in checked_sum?",
                                                          revisions={CORE: "main"})["payload"]["passages"]],
    }


def os_walk() -> dict[str, Any]:
    desk = Programme()
    pack = desk.answer("When does the kernel print its banner?", OS)
    boot = machine_record(emulator())
    level = classify(boot, created_at=NOW)
    emulated = desk.judge([pack, boot, level], "boot_reached", "emulated")
    before = desk.stands(emulated)
    # The same emulated run, offered where a physical board is required.
    as_board = desk.judge([pack, boot, level], "boot_reached", "emulated", wanted="physical")
    hosted = desk.judge([pack, boot, level], "boot_reached", "hosted", wanted="physical")
    board = classify(machine_record(physical()), created_at=NOW)
    changed = desk.judge([pack, boot, level], "boot_reached", "emulated")
    desk.world.store.revoke(sha256(canonical(boot)))
    return {
        "cited": sorted(item["citation"]["path"] for item in pack["payload"]["passages"]),
        "level": level["payload"].get("level"), "verdict": outcome(emulated)[0], "verdict_before": before,
        "emulated_run_for_a_physical_requirement": outcome(as_board),
        "hosted_run_for_a_physical_requirement": outcome(hosted),
        "emulator_named_as_board": refusal(machine_record, physical(board={**physical()["board"], "model": "QEMU q35"})),
        "unmeasured_board": [board["payload"]["level"], *outcome(board)],
        "applies_to_another_kernel": applies_to(level, machine="qemu:q35:tcg", firmware="synthetic-ovmf", kernel=digest("9")),
        "applies_to_this_kernel": applies_to(level, machine="qemu:q35:tcg", firmware="synthetic-ovmf", kernel=KERNEL),
        "verdict_after_the_boot_record_is_revoked": desk.stands(changed),
    }


if __name__ == "__main__":
    print(json.dumps({"as_of": T0, "core": core_walk(), "os": os_walk()}, indent=2, default=str))
