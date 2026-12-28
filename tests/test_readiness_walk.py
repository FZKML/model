"""Random histories of events, resolutions, rollbacks and claims. Only a claim may ever raise a level (#43)."""

import random

from readiness_support import DOMAIN, climbed
from support import ContractTest

from fzkml_common import ContractError
from trust_support import T1

HEIGHT = 2


class First(ContractTest):
    """Each class runs in its own process, so two of them share the work."""

    seeds = (0, 1)

    def walk(self, seed: int, steps: int) -> set[str]:
        rng = random.Random(seed)
        world = climbed(HEIGHT)
        self.addCleanup(world.close)
        open_: dict[str, int] = {}
        known: list[str] = []
        done = set()
        top = HEIGHT
        for _ in range(steps):
            before, level = top, rng.randint(0, HEIGHT)
            step = rng.choice(("event", "settle", "rollback", "rehearsal", "claim", "blind claim"))
            if step == "event":
                kind = rng.choice(("critical_regression", "unauthorized_action"))
                name = world.happens(kind, level=level)
                open_[name] = level
                known.append(name)
            elif step == "settle" and open_:
                name = rng.choice(sorted(open_))
                world.settle(name)
                del open_[name]
            elif step == "rollback":
                known.append(world.back_to(level))
            elif step == "rehearsal":
                world.back_to(level, rehearsal=True)
            elif step.endswith("claim"):
                named = sorted(known) if step == "claim" else []
                frozen = any(first <= level for first in open_.values())
                try:
                    world.readiness.claim(world.ask(level, acknowledges=named), T1)
                except ContractError as error:
                    step += f" refused: {error.code}"
                    if frozen:
                        self.assertEqual(error.code, "advancement_frozen")
                else:
                    self.assertFalse(frozen, "a frozen level was claimed")
            done.add(step)
            found = world.look()
            states = "".join(item["state"][0] for item in found["levels"])
            top = -1 if found["effective_level"] is None else found["effective_level"]
            if step not in ("claim", "blind claim"):
                self.assertLessEqual(top, before, step)
            if step == "rehearsal":
                self.assertEqual(top, before)
            if step == "rollback":
                self.assertLessEqual(top, level)
            # Nothing at or above an open event stands, and nothing stands on a level that does not.
            if open_:
                self.assertLess(top, min(open_.values()))
                self.assertNotIn("Q", states[min(open_.values()):])
            self.assertNotIn("Q", states.lstrip("Q"))
        return done

    def test_nothing_but_a_claim_raises_a_level(self) -> None:
        done: set[str] = set()
        for seed in self.seeds:
            with self.subTest(seed=seed):
                done |= self.walk(seed, 14)
        # The walks reach every kind of step, and both refusals that matter.
        self.assertLessEqual({
            "event", "settle", "rollback", "rehearsal", "claim", "claim refused: advancement_frozen",
            "blind claim refused: requalification_required"}, done)


class Second(First):
    seeds = (2, 9)
