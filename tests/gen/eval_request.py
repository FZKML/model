"""Evaluation record fixtures. The tasks behind them are toys."""

from eval_support import RUN, EvalWorld
from support import copy, encode, reseal
from trust_support import T0


def build() -> dict[str, bytes]:
    world = EvalWorld()
    commitment = world.register()
    run = world.open()
    access = world.ask("runner", "deliver", item=world.custody.handles(RUN)[0])["record"]
    receipt = world.custody.close_run(world.ask("custodian", "close"), T0)
    exposure = world.custody.exposure("historical:agent-03", 50, None, 0, T0)
    world.close()
    telling, itemized, reusable = copy(commitment), copy(receipt), copy(exposure)
    telling["payload"]["answers"] = ["vermilion"]
    itemized["payload"]["items"] = [{"correct": True}]
    reusable["payload"]["permitted_use"] = "qualification"
    files = {
        "valid/access.json": access,
        "valid/commitment.json": commitment,
        "valid/run.json": run,
        "valid/receipt-incomplete.json": receipt,
        "valid/exposure-historical-tasks.json": exposure,
        "invalid/unknown_field--commitment-with-answers.json": reseal(telling),
        "invalid/unknown_field--receipt-with-items.json": reseal(itemized),
        "invalid/schema_violation--exposed-tasks-qualify.json": reseal(reusable),
    }
    return {name: encode(record) for name, record in files.items()}
