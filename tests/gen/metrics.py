"""Metrics fixtures. All numbers are invented."""

from metrics_support import MISSING, SECRET, MetricsWorld
from observability import Budget, run_key
from observability.collect import ATTEMPT, CONFLICT, REVIEW
from support import NOW, copy, encode, reseal


def build() -> dict[str, bytes]:
    world = MetricsWorld()
    empty = world.summary("empty")
    world.attempt("one", 1, state="FAILED")
    world.attempt("one", 2)
    world.review("one")
    complete = world.summary()
    world.attempt("two", cost=MISSING, state="TIMED_OUT")
    incomplete = world.summary("incomplete")
    try:
        world.attempt("two")
    except ValueError:
        pass
    budget = Budget(world.ledger, "weekly", 1000)
    run = run_key(SECRET, "one")
    held = budget.admit(run, 1, 500, NOW)
    settled = budget.settle(run, 1, 100, NOW)
    attempt, review = world.ledger.history(ATTEMPT)[0], world.ledger.history(REVIEW)[0]
    conflict = world.ledger.history(CONFLICT)[0]
    world.close()

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    return {
        "valid/attempt.json": encode(attempt),
        "valid/review.json": encode(review),
        "valid/conflict.json": encode(conflict),
        "valid/reservation-open.json": encode(held),
        "valid/reservation-settled.json": encode(settled),
        "valid/summary-complete.json": encode(complete),
        "valid/summary-incomplete.json": encode(incomplete),
        "valid/summary-empty.json": encode(empty),
        "invalid/unknown_field--prompt.json": broken(attempt, prompt="synthetic"),
        "invalid/unknown_field--accepted-by-producer.json": broken(attempt, accepted=True),
        "invalid/schema_violation--readable-run.json": broken(attempt, run="task-one"),
        "invalid/schema_violation--free-text-class.json": broken(attempt, task_class="login page"),
        "invalid/schema_violation--unnamed-status.json": broken(complete, status="GOOD"),
    }
