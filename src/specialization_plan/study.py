"""What a specialization study has to fix before anyone may run it. Nothing here can run it."""

from collections.abc import Mapping
from typing import Any

DOMAINS = (
    "federated_learning", "zk_arithmetic", "privacy_accounting", "rust_no_std", "ci_evidence", "os_assurance", "cited_engineering",
)
ARMS = ("baseline", "retrieval", "tools", "lora", "qlora")
TRAINED = ("lora", "qlora")
_PINS = ("base", "tokenizer", "runtime")
_ADAPTER_PINS = ("adapter_base", "adapter_tokenizer", "training_code", "target_modules", "rank", "hyperparameters")
METRICS = {
    "quality", "calibration", "throughput", "memory", "cost_per_verified_result", "general_tasks",
}
GATES = {"critical_controls", "mandatory_calculations", "unauthorized_actions"}


def gaps(study: Mapping[str, Any], split: Mapping[str, Any]) -> list[str]:
    """Everything that keeps the study from starting. **It is never empty**: permission is not given here."""
    found = {"owner_authorization_not_obtained", "independent_review_not_obtained", "custody_check_not_obtained"}
    if study["split"] is None or study["split"] != split["items_sha256"]:
        found.add("split_not_pinned")
    for part in ("train", "validation", "test"):
        if not split[part]:
            found.add(f"no_{part}_items")
    arms = {arm["arm"]: arm for arm in study["arms"]}
    if len(arms) != len(study["arms"]):
        found.add("arm_repeated")
    found |= {f"arm_missing:{name}" for name in ("baseline", "retrieval") if name not in arms}
    for name, arm in arms.items():
        found |= {f"unpinned:{name}:{pin}" for pin in _PINS if arm[pin] is None}
        if name in TRAINED:
            found |= {f"unpinned:{name}:{pin}" for pin in _ADAPTER_PINS if not arm[pin]}
            # A LoRA or QLoRA adapter fits only the weights and the tokenizer that it was made for.
            for pin in ("base", "tokenizer"):
                if arm[f"adapter_{pin}"] is not None and arm[f"adapter_{pin}"] != arm[pin]:
                    found.add(f"adapter_{pin}_mismatch:{name}")
        elif any(arm[pin] for pin in _ADAPTER_PINS):
            found.add(f"adapter_in_untrained_arm:{name}")
    # Otherwise a difference could come from another base model, and not from the training.
    if len({arm["base"] for arm in arms.values()}) > 1:
        found.add("arms_differ_in_base")
    if len(study["seeds"]) < 3 or len(set(study["seeds"])) != len(study["seeds"]):
        found.add("too_few_seeds")
    metrics = {metric["name"] for metric in study["metrics"]}
    found |= {f"metric_missing:{name}" for name in METRICS - metrics}
    found |= {f"margin_missing:{metric['name']}" for metric in study["metrics"] if metric["margin"] is None}
    found |= {f"gate_missing:{name}" for name in GATES - set(study["gates"])}
    found |= {f"budget_missing:{name}" for name, most in study["budget"].items() if most is None}
    if study["frozen_baseline"] is None:
        found.add("rollback_missing")
    return sorted(found)


def promotion_gaps(adapter: Mapping[str, Any], fallen: Mapping[str, Any]) -> list[str]:
    """What keeps an adapter out of use. A good result is not enough, and only the ledger of #43 can promote."""
    found = {"promotion_belongs_to_the_ledger"}
    if adapter["name"] in fallen["adapters"]:
        found.add("training_data_withdrawn")
    if adapter["format"] != "safetensors":
        found.add("unsafe_format")
    if adapter["qualification"] is None:
        found.add("not_qualified")
    elif adapter["qualification"] != adapter["build"]:
        found.add("qualified_for_another_build")
    return sorted(found)
