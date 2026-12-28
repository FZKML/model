"""Synthetic split and study plan (#171)."""

from specialization_support import CUTOFF, LATE, NOW, UNTIL, digest, item, study
from support import ACTOR, copy, encode, reseal
from support import NOW as SEALED

from fzkml_common import reference, seal
from specialization_plan import adapter_manifest, compile_split, gaps, lineage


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
    listed = record("specialization.lineage", lineage(items), reference("split", split))
    made = record("specialization.adapter", adapter_manifest(
        "adapter:invented", study=draft, split=plan, arm="lora", seed=1, items=[row for row in items if row["id"] in plan["train"][:3]],
        files={name: digest(name) for name in ("adapter_config.json", "adapter_model.safetensors")},
        used={"device_hours": 0, "memory_bytes": 0, "storage_bytes": 0, "cost_micros": 0},
    ), reference("study", whole))
    real, passed, marked = copy(made), copy(made), copy(listed)
    real["payload"]["synthetic"] = False
    passed["payload"]["qualification"] = digest("qualified")
    marked["payload"]["items"][0]["sketch"] = ["0" * 16]
    allowed, told, pickled, ready = copy(whole), copy(split), copy(whole), copy(whole)
    allowed["payload"]["authorization"] = "OBTAINED"
    told["payload"]["text"] = "invented"
    pickled["payload"]["adapter_format"] = "pickle"
    ready["payload"]["gaps"] = []
    return {
        "valid/split.json": encode(split),
        "valid/study.json": encode(whole),
        "valid/lineage.json": encode(listed),
        "valid/adapter.json": encode(made),
        "invalid/schema_violation--adapter-that-is-not-synthetic.json": encode(reseal(real)),
        "invalid/schema_violation--adapter-that-is-qualified.json": encode(reseal(passed)),
        "invalid/unknown_field--lineage-with-a-sketch.json": encode(reseal(marked)),
        "invalid/schema_violation--study-that-authorizes-itself.json": encode(reseal(allowed)),
        "invalid/schema_violation--study-without-a-gap.json": encode(reseal(ready)),
        "invalid/schema_violation--adapter-as-a-pickle.json": encode(reseal(pickled)),
        "invalid/unknown_field--split-with-a-text.json": encode(reseal(told)),
    }
