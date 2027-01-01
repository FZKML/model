"""Versioned curriculum classification and deterministic reference checks."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fzkml_common import ContractError, canonical, sha256

from ..dataset import check_example


@dataclass(frozen=True)
class Topic:
    stage: str
    domain: str
    task: str
    prerequisites: tuple[str, ...] = ()


TOPICS = {
    "mathematics": Topic("foundations", "zk_arithmetic", "mathematics"),
    "algorithms": Topic("foundations", "cited_engineering", "evidence_grounded_engineering", ("mathematics",)),
    "data_structures": Topic("foundations", "cited_engineering", "evidence_grounded_engineering", ("algorithms",)),
    "python": Topic("foundations", "cited_engineering", "evidence_grounded_engineering", ("data_structures",)),
    "rust": Topic("foundations", "rust_no_std", "rust_generation_and_debugging", ("data_structures",)),
    "machine_learning": Topic("learning_systems", "cited_engineering", "scientific_claims", ("python", "mathematics")),
    "neural_networks": Topic("learning_systems", "cited_engineering", "scientific_claims", ("machine_learning",)),
    "optimization": Topic("learning_systems", "cited_engineering", "scientific_claims", ("machine_learning",)),
    "distributed_systems": Topic("learning_systems", "os_assurance", "os_and_kernel", ("algorithms", "rust")),
    "numerical_methods": Topic("learning_systems", "zk_arithmetic", "mathematics", ("mathematics", "python")),
    "defensive_security": Topic("security", "ci_evidence", "evidence_grounded_engineering", ("python", "rust")),
    "secure_programming": Topic("security", "rust_no_std", "rust_generation_and_debugging", ("defensive_security",)),
    "cryptography": Topic("security", "zk_arithmetic", "cryptography_explanations", ("mathematics", "secure_programming")),
    "encryption": Topic("security", "ci_evidence", "cryptography_explanations", ("cryptography",)),
    "key_management": Topic("security", "ci_evidence", "cryptography_explanations", ("encryption",)),
    "commitments": Topic("proof_systems", "zk_arithmetic", "proof_obligations", ("cryptography",)),
    "arithmetic_circuits": Topic("proof_systems", "zk_arithmetic", "proof_obligations", ("mathematics",)),
    "zero_knowledge": Topic("proof_systems", "zk_arithmetic", "proof_obligations", ("commitments", "arithmetic_circuits")),
    "zkml": Topic("proof_systems", "zk_arithmetic", "proof_obligations", ("zero_knowledge", "neural_networks")),
    "verifiable_computation": Topic("proof_systems", "zk_arithmetic", "proof_obligations", ("zero_knowledge",)),
    "federated_learning": Topic("federation", "federated_learning", "federated_architecture", ("distributed_systems", "machine_learning")),
    "secure_aggregation": Topic("federation", "federated_learning", "federated_architecture", ("federated_learning", "cryptography")),
    "differential_privacy": Topic("federation", "privacy_accounting", "federated_architecture", ("federated_learning", "mathematics")),
    "federated_optimization": Topic("federation", "federated_learning", "federated_architecture", ("federated_learning", "optimization")),
}
# #37's public-practice marker. Keep it as data to avoid importing evaluator custody.
PUBLIC_PRACTICE_MARKER = "[fzkml-development-task]"
STAGES = ("foundations", "learning_systems", "security", "proof_systems", "federation", "mixed_engineering")


def pin(value: Any) -> str:
    return sha256(canonical(value))


def classify(checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive stage and prerequisites from the checked skills."""
    topics = [check["topic"] for check in checks]
    if len(set(topics)) != len(topics) or any(topic not in TOPICS for topic in topics):
        raise ContractError("curriculum_topic_invalid")
    stages = {TOPICS[topic].stage for topic in topics}
    if len(topics) > 1 and len(stages) < 2:
        raise ContractError("curriculum_mixed_stage_missing")
    primary = TOPICS[topics[0]]
    return {
        "stage": "mixed_engineering" if len(topics) > 1 else primary.stage,
        "topics": sorted(topics),
        "prerequisites": sorted({key for topic in topics for key in TOPICS[topic].prerequisites} - set(topics)),
        "domain": primary.domain,
        "task": primary.task,
    }


def exercise(check: Mapping[str, Any], context: str) -> dict[str, Any]:
    return {"synthetic": True, "recipe": check["recipe"], "inputs": check["inputs"], "answer": check["answer"],
            "context": context}


def evidence_pin(source: Mapping[str, Any], check: Mapping[str, Any]) -> str:
    return pin({"reference_version": "1.0.0", "source": source, "topic": check["topic"],
                "recipe": check["recipe"], "inputs": check["inputs"]})


def verify_checks(task: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Check only the scoped numeric or boolean assertion against its exact fixture inputs."""
    results = []
    for check in task["checks"]:
        if evidence_pin(task["source"], check) != check["evidence"]:
            raise ContractError("curriculum_evidence_mismatch")
        result = check_example(exercise(check, task["prompt"]))
        if not result["passed"]:
            raise ContractError("incorrect_generated_example")
        results.append({"topic": check["topic"], "checker": result["checker"],
                        "evidence": check["evidence"], "exercise": result["example"]})
    return results
