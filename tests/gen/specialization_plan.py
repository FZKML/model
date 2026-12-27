"""Synthetic split and study plan (#171)."""

from specialization_support import CUTOFF, LATE, NOW, UNTIL, item, study
from support import ACTOR, copy, encode, reseal
from support import NOW as SEALED

from fzkml_common import reference, seal
from specialization_plan import compile_split, gaps


def build() -> dict[str, bytes]:
    items = [item(f"early-{number}") for number in range(20)] + [item(f"late-{number}", observed_at=LATE) for number in range(4)]
    items += [item("no-rights", rights=None), item("gone", withdrawn=True)]
    plan = compile_split(items, exposed=[], cutoff=CUTOFF, now=NOW, until=UNTIL, seed=1)

    def record(kind: str, payload: dict, *inputs: dict) -> dict:
        return seal(
            kind=kind, subject_id="synthetic:specialization", purpose="evidence", actor=ACTOR, policy_epoch=0, created_at=SEALED,
            inputs=list(inputs), outcome="NO_DECISION", reasons=["owner_authorization_not_obtained"], payload=payload,
        )

    split = record("specialization.split", plan)
    draft = study(plan)
    whole = record("specialization.study", {**draft, "gaps": gaps(draft, plan)}, reference("split", split))
    allowed, told, pickled, ready = copy(whole), copy(split), copy(whole), copy(whole)
    allowed["payload"]["authorization"] = "OBTAINED"
    told["payload"]["text"] = "invented"
    pickled["payload"]["adapter_format"] = "pickle"
    ready["payload"]["gaps"] = []
    return {
        "valid/split.json": encode(split),
        "valid/study.json": encode(whole),
        "invalid/schema_violation--study-that-authorizes-itself.json": encode(reseal(allowed)),
        "invalid/schema_violation--study-without-a-gap.json": encode(reseal(ready)),
        "invalid/schema_violation--adapter-as-a-pickle.json": encode(reseal(pickled)),
        "invalid/unknown_field--split-with-a-text.json": encode(reseal(told)),
    }
