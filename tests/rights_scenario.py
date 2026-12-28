"""A long random story about rights, told the same way to any version of the engine (#165).

  PYTHONPATH=src:tests python3 tests/rights_scenario.py SEEDS STEPS

prints how often each answer was given, and a digest of all answers. To compare with another commit, put its ``src`` and
``tests`` on the path and run this file. It uses nothing that is new in this version.
"""

import random
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from fzkml_common import ContractError, Ledger, Record, seal
from fzkml_common.canonical import payload_digest
from rights_support import READER, RightsWorld
from source_identity import Resolutions
from source_support import artifact, git, member, repository, subject
from support import digest
from trust_boundary import Principal
from trust_support import LATER

SETTLER = Principal("governance:source", "governance", frozenset({"source_reviewer"}), "org-s", LATER)
OBSERVER = Principal("worker:observer", "acquisition", frozenset({"observer"}), "org-o", LATER)
OPERATIONS = ("rag", "retrieval", "storage")
PURPOSES = ("evaluation", "internal_research")
AUDIENCES = ("named_principals", "organization", "public")
CONDITIONS = ("attribution", "local_processing_only")
PEOPLE = {"reader": READER, "other": "worker:other", "kin": "worker:kin"}
REVIEWERS = ("rights", "rights_two", "rights_0", "rights_1")


class Story:
    def __init__(self, folder: Path, seed: int, engine: Any = None) -> None:
        self.paths = [str(folder / name) for name in ("store", "ledger")]
        self.choose, self.engine = random.Random(seed), engine
        self.minute = 0
        self.files: list[Record] = []
        self.grants: dict[str, tuple[Record, Record]] = {}
        self.decisions: list[tuple[str, Record]] = []
        self.answers: list[Any] = []
        self.open()
        for number in range(2):
            repo = repository(number=str(number + 1))
            box = artifact(b"box %d" % number, name=f"box-{number}")
            for item in (repo, box, *(git("blob", b"%d %d" % (number, part), repo) for part in range(2)),
                         member(box, "a/b", b"part")):
                self.files.append(self.world.add(item))

    def open(self) -> None:
        self.world = RightsWorld(*self.paths)
        for name, who in (("settler", SETTLER), ("watcher", OBSERVER)):
            self.world.authority.enroll(who, name, name.encode().ljust(32, b"-"), LATER)
        if self.engine:
            self.world.engine = self.engine(self.world.store, self.world.ledger, self.world.authority)

    def at(self) -> str:
        return f"2030-01-01T{self.minute // 60:02}:{self.minute % 60:02}:00Z"

    def some(self, values: Any) -> list[Any]:
        """Often all of them, or hardly any request would match a grant."""
        return sorted(values if self.choose.random() < 0.7 else self.choose.sample(values, self.choose.randint(1, len(values))))

    def tell(self, steps: int) -> list[Any]:
        acts = {self.grant: 5, self.revise: 5, self.revoke: 0.4, self.dispute_source: 0.4, self.settle: 0.6,
                self.new_epoch: 0.2, self.restart: 0.4, self.restore: 0.1, self.decide: 8, self.use: 8}
        for act in self.choose.choices(list(acts), list(acts.values()), k=steps):
            self.minute += self.choose.choice((0, 0, 0, 0, 1))
            try:
                answer = act()
            except ContractError as error:
                answer = error.code
            self.answers.append([act.__name__, answer])
        return self.answers

    def terms(self) -> dict[str, Any]:
        choose = self.choose
        first = self.minute + choose.choice((0, 0, 0, 5))
        last = first + choose.choice((5, 600, 600))
        return {
            "operations": self.some(OPERATIONS), "purposes": self.some(PURPOSES),
            "principals": sorted(PEOPLE[name] for name in self.some(("reader", "other"))),
            "audience": choose.choice((*AUDIENCES, "public")), "conditions": self.some(CONDITIONS) if choose.random() < 0.2 else [],
            "verification": "VERIFIED" if choose.random() < 0.95 else "NOT_VERIFIED",
            "not_before": f"2030-01-01T{first // 60:02}:{first % 60:02}:00Z",
            "expires_at": f"2030-01-01T{last // 60 % 24:02}:{last % 60:02}:00Z",
        }

    def review(self, file: Record, name: str, previous: Record | None, **changes: Any) -> Record:
        """A grant signed at the present minute, by any of the reviewers."""
        world, by = self.world, self.choose.choice(REVIEWERS)
        body = world.grant_statement(file, name, **changes, **self.terms())["record"]["payload"]
        return world.engine.record_grant(world.signed(
            by, "rights.grant", "rights_reviewer", body, subject_id=f"rights:grant:{name}", previous=previous,
            created_at=self.at(),
        ), self.at())

    def grant(self) -> str:
        name, file = f"g{len(self.answers)}", self.choose.choice(self.files)
        effect = "prohibit" if self.choose.random() < 0.08 else "permit"
        made = self.review(file, name, None, effect=effect)
        self.grants[name] = (file, made)
        return "granted"

    def revise(self) -> str:
        if not self.grants:
            return "nothing"
        name = self.choose.choice(sorted(self.grants))
        file, last = self.grants[name]
        status = self.choose.choice((*["active"] * 6, "withdrawn", "disputed"))
        made = self.review(file, name, last, status=status, effect=last["payload"]["effect"])
        self.grants[name] = (file, made)
        return status

    def revoke(self) -> str:
        # Two reviewers stay, so the story goes on.
        digests = [last["envelope"]["digest"] for _, last in self.grants.values()]
        self.world.store.revoke(self.choose.choice(["governance:rights-0", "governance:rights-1", *digests]))
        return "revoked"

    def dispute_source(self) -> str:
        """The same published name with other bytes. This blocks both."""
        number = self.choose.randrange(2)
        self.files.append(self.world.add(artifact(
            b"other %d" % len(self.answers), name=f"box-{number}", policy_epoch=self.world.store.epoch)))
        return "seen"

    def settle(self) -> str:
        number, world = self.choose.randrange(2), self.world
        registry, chosen = world.engine.registry, artifact(b"box %d" % number, name=f"box-{number}", at=self.at(),
                                                      policy_epoch=world.store.epoch)
        registry.observe(chosen, origin=f"https://git.invalid/{len(self.answers)}", audience="public")
        group, conflicts = registry.conflict(chosen["payload"])
        body = {
            "schema_version": "1.0.0", "status": "active", "selected": subject(chosen),
            "rejected": sorted(group - {subject(chosen)}),
            "conflicts": sorted(item["envelope"]["digest"] for item in conflicts),
            "evidence": registry.occurrences(subject(chosen))[-1]["envelope"]["digest"], "proof_digest": digest("e"),
        }
        name = registry.conflict_id(chosen["payload"])
        self.minute += 1
        Resolutions(world.store, world.authority).record(world.authority.sign("settler", seal(
            kind="source.resolution", subject_id=name, payload=body, purpose="governance",
            actor={"id": SETTLER.id, "role": "source_reviewer"}, policy_epoch=world.store.epoch, created_at=self.at(),
            previous=world.store.records.head("source.resolution", name),
        )), self.at(), content=b"box %d" % number)
        return "settled"

    def new_epoch(self) -> int:
        return int(self.world.store.advance_epoch(self.world.ledger, "synthetic"))

    def restart(self) -> str:
        self.world.close()
        self.open()
        return "opened"

    def restore(self) -> str:
        """An empty product ledger under the same governance store. Every earlier decision is unknown."""
        self.world.close()
        for suffix in ("", "-wal", "-shm"):
            Path(self.paths[1] + suffix).unlink(missing_ok=True)
        self.open()
        refused = self.decide() if self.world.store.epoch else "no epoch yet"
        self.world.store.synchronize(self.world.ledger, "synthetic")
        return str(refused)

    def decide(self) -> list[Any]:
        by = self.choose.choice(("reader", "reader", "reader", "other", "kin"))
        sources = self.choose.sample(self.files, self.choose.choice((1, 1, 1, 2, 4)))
        sources = [item for item in sources if item["payload"]["artifact"]] or [self.files[1]]
        body = self.world.ask(
            *sources, operation=self.choose.choice(OPERATIONS), audience=self.choose.choice(AUDIENCES[:2]),
            declared_purpose=self.choose.choice(PURPOSES),
            accepted_conditions=list(CONDITIONS) if self.choose.random() < 0.8 else [],
        )["record"]["payload"]
        asked = self.world.signed(by, "rights.request", "rights_requester", body,
                                  subject_id="synthetic:rights-request", created_at=self.at())
        made = self.world.engine.decide(asked, self.at())
        self.decisions.append((PEOPLE[by], made))
        body = made["payload"]
        return [body["reason"], body["grants"], body["conditions"], body["expires_at"], made["envelope"]["digest"]]

    def picked(self) -> tuple[Record, dict[str, str]]:
        """Mostly a recent decision that was allowed, now and then one put to the wrong use."""
        allowed = [item for item in self.decisions if item[1]["payload"]["allowed"]]
        principal, made = self.choose.choice(allowed[-4:] if allowed and self.choose.random() < 0.9 else self.decisions)
        body = made["payload"]
        use = {"principal": principal, "operation": body["operation"], "now": self.at(),
               "identity": self.choose.choice(body["sources"])["identity"]}
        if self.choose.random() < 0.1:
            use[self.choose.choice(("principal", "operation", "identity"))] = "worker:other"
        return made, use

    def use(self) -> str:
        if not self.decisions:
            return "nothing"
        made, use = self.picked()
        with self.world.engine.using(made, **use):
            return "used"


def tally(answers: list[Any]) -> Counter[str]:
    return Counter(f"{act}: {answer[0] if isinstance(answer, list) else answer}" for act, answer in answers)


def main(seeds: int, steps: int) -> None:
    everything = []
    for seed in range(seeds):
        with tempfile.TemporaryDirectory() as folder:
            story = Story(Path(folder), seed)
            everything += story.tell(steps)
            story.world.close()
    for name, count in sorted(tally(everything).items()):
        print(f"{count:6} {name}")
    print(len(everything), "steps", payload_digest({"answers": everything}), Ledger.__module__)


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
