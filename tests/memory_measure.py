"""Time admission and removal with many synthetic lessons in the store. Not a test: timings prove nothing.

    PYTHONPATH=src:.:tests python3 tests/memory_measure.py 10 100 1000

Lessons beyond the measured ones are written straight into the ledger, with the records an admission leaves.
"""

import sys
import tempfile
import time
from collections.abc import Callable
from typing import Any

from memory_support import Library, key_of
from source_support import subject
from trust_support import T1

from fzkml_common import canonical, seal, sha256


def fill(lib: Library, pattern: str, count: int, name: str) -> list[str]:
    """Copies of an admitted lesson that differ in their text."""
    candidate = lib.ledger.head("admission.candidate", pattern)
    decision = lib.ledger.head("admission.decision", pattern)
    assert candidate is not None and decision is not None
    keys = []
    with lib.store.transaction(), lib.ledger.transaction():
        lib.memory.db.execute("BEGIN")
        for number in range(count):
            text = f"{name} lesson {number}."
            body = {**candidate["payload"], "content_digest": sha256(text.encode())}
            key = f"memory:item:{sha256(canonical(body))[7:]}"
            first = again(lib, candidate, key, body)
            again(lib, decision, key, {**decision["payload"], "content_digest": body["content_digest"],
                                       "candidate": first["envelope"]["digest"]})
            lib.memory._put(key, "admitted", "worker:author", [], text)
            keys.append(key)
        lib.memory.db.execute("COMMIT")
    return keys


def again(lib: Library, record: Any, key: str, payload: dict[str, Any]) -> Any:
    envelope = record["envelope"]
    made = seal(kind=envelope["kind"], subject_id=key, payload=payload, purpose=envelope["purpose"],
                actor=envelope["actor"], policy_epoch=lib.store.epoch, created_at=T1, inputs=envelope["inputs"])
    lib.ledger.append(made)
    return made


def measure(count: int) -> dict[str, float]:
    times: dict[str, float] = {}

    def clock(name: str, call: Callable[[], Any]) -> Any:
        started = time.perf_counter()
        result = call()
        times[name] = time.perf_counter() - started
        return result

    with tempfile.TemporaryDirectory() as folder:
        lib = Library(folder)
        alpha, beta = lib.permitted("alpha"), lib.permitted("beta")
        one, other = lib.lesson(alpha), lib.lesson(beta, text="From another source.")
        half = fill(lib, one, count // 2, "alpha")
        fill(lib, other, count - count // 2, "beta")
        candidate = lib.propose(alpha, text="A new lesson.")
        clock("observe", lib.look)
        clock("admit", lambda: lib.admit(candidate, alpha, look=False))
        clock("read", lambda: lib.read(one, alpha))
        parents = (one, *half)[:255]
        above = lib.summarize("A wide summary.", parents, alpha)
        clock("admit a summary", lambda: lib.admit(above, alpha, look=False))
        clock("read a summary", lambda: lib.read(key_of(above), alpha))
        clock("purge nothing", lambda: lib.memory.purge(T1))
        clock("withdraw", lambda: lib.withdraw_item(subject(alpha)))
        clock("is it gone", lambda: lib.memory.dead(key_of(above)))
        done = clock("purge half", lambda: lib.memory.purge(T1))
        assert done["payload"]["complete"] and len(done["payload"]["removed"]) == count // 2 + 3
        lib.close()
    return {**times, "summary of": float(len(parents))}


if __name__ == "__main__":
    for size in map(int, sys.argv[1:]):
        found = measure(size)
        print(f"{size:6}", *(f"{name} {value:.3f}" for name, value in found.items()), sep=" | ", flush=True)
