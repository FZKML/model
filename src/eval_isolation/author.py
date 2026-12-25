"""For whoever writes new tasks: read them from a private file and screen them before they are registered.

Nothing here prints or returns a prompt, an answer or a task name. A finding is a number and a code.
"""

import secrets
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from fzkml_common import ContractError, loads

from .similarity import carries, near_duplicate, telling

DEVELOPMENT = "[fzkml-development-task]"
"""In the prompt of every generated practice task. Such a task is public and can never be a blind one."""


@dataclass(frozen=True)
class Task:
    id: str
    category: str
    prompt: str
    answer: str
    canary: str
    """A random string placed in the answer material. Finding it anywhere else proves a leak."""


def read_tasks(path: Path) -> list[Task]:
    """Tasks from a private JSON file: a list of objects with id, category, prompt and answer.

    Each answer gets a fresh random canary, so an author cannot forget one or use it twice.
    """
    place = path.resolve()
    if any((parent / ".git").exists() for parent in place.parents):
        raise ContractError("custody_inside_repository")
    if place.stat().st_mode & 0o077:
        raise ContractError("custody_readable_by_others")
    rows = loads(place.read_bytes())
    if not isinstance(rows, list) or not rows:
        raise ContractError("invalid_task_set")
    made = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "category", "prompt", "answer"} or not all(
            isinstance(value, str) and value.strip() for value in row.values()
        ):
            raise ContractError("invalid_task_set")
        canary = f"canary-{secrets.token_hex(16)}"
        made.append(Task(row["id"], row["category"], row["prompt"], f"{row['answer']}\n[{canary}]", canary))
    return made


def duplicate_answers(tasks: Sequence[Task], held: Iterable[tuple[str, str]] = ()) -> set[int]:
    """Positions of tasks whose answer, if long enough to recognize, was used before."""
    known = [answer.replace(canary, "") for answer, canary in held]
    found = set()
    for index, task in enumerate(tasks):
        answer = task.answer.replace(task.canary, "")
        if telling(answer) and any(carries(other, answer) or (telling(other) and carries(answer, other)) for other in known):
            found.add(index)
        known.append(answer)
    return found


def screen(tasks: Sequence[Task], prior: Iterable[str] = ()) -> list[tuple[int, str]]:
    """Everything that would stop a registration, as (position, code). Empty means nothing was found.

    ``prior`` is every known earlier task text, exposed ones included. A clean result says that no copy was
    found in ``prior``, not that nobody has seen the tasks.
    """
    earlier = list(prior)
    found = {(index, "duplicate_answer") for index in duplicate_answers(tasks)}
    names: set[str] = set()
    for index, task in enumerate(tasks):
        if task.id in names:
            found.add((index, "duplicate_id"))
        names.add(task.id)
        if DEVELOPMENT in task.prompt:
            found.add((index, "development_task"))
        if carries(task.prompt, task.canary):
            found.add((index, "canary_in_prompt"))
        if any(near_duplicate(task.prompt, other) for other in earlier):
            found.add((index, "near_duplicate"))
        earlier.append(task.prompt)
    return sorted(found)
