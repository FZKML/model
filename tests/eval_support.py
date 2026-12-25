"""A synthetic evaluator. Every task and answer here is a toy and is public on purpose."""

import tempfile
from pathlib import Path
from typing import Any

from eval_isolation import Custody, Task
from fzkml_common import canonical, seal, sha256
from support import digest
from trust_boundary import Principal
from trust_support import LATER, T0, World

SET, RUN = "synthetic:set:1", "synthetic:run:1"
SECRET = b"synthetic custody secret, 32 bytes+"
PROTOCOL = digest("5")
RUBRIC = "One point for the right colour."

_TEXTS = {
    "t1": ("What colour is the synthetic zebra finch in the first invented story about a harbour?", "vermilion"),
    "t2": ("Name the pretend river that crosses the second made up valley near the old mill.", "the Quillwater"),
    "t3": ("Which imaginary tool did the third invented carpenter leave beside the unfinished boat?", "a brass spokeshave"),
}
TASKS = [
    Task(name, "comprehension" if name != "t3" else "research", prompt, f"{answer} [canary-{name}-4417093258]", f"canary-{name}-4417093258")
    for name, (prompt, answer) in _TEXTS.items()
]


def person(name: str, role: str, controller: str) -> Principal:
    return Principal(f"evaluation:{name}", "governance", frozenset({f"eval_{role}"}), controller, LATER)


PEOPLE = {
    "author": person("author", "author", "org-x"),
    "custodian": person("custodian", "custodian", "org-y"),
    "runner": person("runner", "runner", "org-w"),
    "candidate": person("candidate", "candidate", "org-w"),
    "scorer": person("scorer", "scorer", "org-z"),
    "second_scorer": person("second-scorer", "scorer", "org-z"),
    "near_scorer": person("near-scorer", "scorer", "org-w"),
    "near_author": person("near-author", "author", "org-w"),
    "near_custodian": person("near-custodian", "custodian", "org-w"),
    "sibling": person("sibling", "candidate", "org-w"),
    "stranger": person("stranger", "candidate", "org-q"),
}


class EvalWorld(World):
    def __init__(self) -> None:
        super().__init__()
        for name, principal in PEOPLE.items():
            self.authority.enroll(principal, name, name.encode().ljust(32, b"-"), LATER)
        self._folder = tempfile.TemporaryDirectory()
        self.path = Path(self._folder.name) / "custody.db"
        self.custody = Custody(self.path, self.authority, SECRET)
        self.count = 0

    def close(self) -> None:
        self.custody.close()
        self._folder.cleanup()
        super().close()

    def ask(self, who: str, action: str, content: Any = None, role: str | None = None, epoch: int | None = None, **changes: Any) -> Any:
        self.count += 1
        payload = {
            "schema_version": "1.0.0", "action": action, "set": SET, "run": RUN, "item": None,
            "content": None if content is None else sha256(canonical(content)),
        }
        return self.authority.sign(who, seal(
            kind="eval_request.access", subject_id=f"synthetic:access:{self.count}", payload={**payload, **changes},
            purpose="evaluation", actor={"id": PEOPLE[who].id, "role": role or min(PEOPLE[who].roles)},
            policy_epoch=self.store.epoch if epoch is None else epoch, created_at=T0,
        ))

    def register(self, tasks: list[Task] = TASKS, by: str = "author", name: str = SET, **options: Any) -> Any:
        content = {"tasks": [vars(item) for item in sorted(tasks, key=lambda item: item.id)], "rubric": RUBRIC}
        return self.custody.register(self.ask(by, "register", content, run=None, set=name), tasks, RUBRIC, T0, **options)

    def open(self, by: str = "custodian", run: str = RUN, name: str = SET, **people: str) -> Any:
        chosen = {"candidate": "candidate", "runner": "runner", "scorer": "scorer", **people}
        content = {**{role: PEOPLE[who].id for role, who in chosen.items()}, "protocol": PROTOCOL}
        return self.custody.open(self.ask(by, "open", content, run=run, set=name), **content, now=T0)

    def answer(self, item: str, output: str = "vermilion", result: dict[str, Any] | None = None, run: str = RUN) -> None:
        """One task from delivery to grade."""
        self.custody.deliver(self.ask("runner", "deliver", item=item, run=run), T0)
        self.custody.submit(self.ask("candidate", "submit", output, item=item, run=run), output, T0)
        self.custody.read_answer(self.ask("scorer", "read_answer", item=item, run=run), T0)
        result = {"correct": True} if result is None else result
        self.custody.grade(self.ask("scorer", "grade", result, item=item, run=run), result, T0)

    def started(self) -> "EvalWorld":
        self.register()
        self.open()
        return self
