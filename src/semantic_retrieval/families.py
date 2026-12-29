"""Synthetic development repositories with disjoint topics, wording and source revisions."""

from collections.abc import Sequence
from difflib import SequenceMatcher
from random import Random

from fzkml_common import ContractError
from retrieval.rank import tokens

from .quality import Item, NAMES

# Each row contains an authored tuning family and an independent test family.
TOPICS = (
    ("cryptography", ("key_registry", "the active public key is named in the registry"),
     ("signature_scope", "the receipt binds the signature to the release digest")),
    ("federated_learning", ("round_manifest", "the coordinator records the selected participants"),
     ("client_quorum", "the round stops when the surviving clients fall below quorum")),
    ("privacy_analysis", ("observer_view", "the observer sees only the published counts"),
     ("retention_window", "the audit service erases samples after the retention window")),
    ("zero_knowledge_verification", ("statement_revision", "the verifier checks the declared public statement"),
     ("proof_receipt", "the receipt names the verification key and the checked statement")),
    ("rust_code", ("feature_switch", "the build enables the marker only on the selected feature"),
     ("checked_conversion", "the conversion rejects values outside the destination type")),
    ("os_architecture", ("boot_record", "the emulator record establishes boot only"),
     ("interrupt_route", "the driver records the interrupt target in the board manifest")),
    ("proof_obligation", ("range_obligation", "the review tracks the upper bound as an open obligation"),
     ("refinement_rule", "the checker results cover the transition but leave initialization open")),
    ("dependency_relationship", ("workspace_manifest", "the local manifest points at the sibling package"),
     ("package_revision", "the lockfile resolves the adapter dependency to the pinned revision")),
    ("ci_investigation", ("job_timeout", "the test worker timed out before it wrote a receipt"),
     ("missing_artifact", "the workflow finished without publishing its verification artifact")),
    ("regression_analysis", ("assertion_count", "the replacement test contains fewer assertions"),
     ("removed_check", "the new test inventory omits the previous compatibility check")),
)


REWORDINGS = (
    ("Where do signing credentials get their published name?", "How does the signed release identify its exact bytes?"),
    ("Which server tracks the devices chosen for training?", "When do remaining participants become too few to finish?"),
    ("What information reaches an outside watcher?", "When does the audit worker wipe retained examples?"),
    ("What public assertion does the checker validate?", "What ties the validation artifact to a particular credential?"),
    ("When does the compiler include the optional marker?", "How are numbers beyond the output range handled?"),
    ("Which evidence applies when startup ran in simulation?", "Where is the peripheral signal destination documented?"),
    ("Which ceiling is still waiting on proof?", "What still needs to be established about the starting state?"),
    ("What refers to a crate next to this one?", "Where is a precise imported component version fixed?"),
    ("Why did the pipeline never produce a test attestation?", "What did a successful workflow leave unpublished?"),
    ("Which validation became weaker after replacement?", "What safeguard disappeared from the latest inventory?"),
)


def check_split(tuning: Sequence[Item], evaluation: Sequence[Item]) -> None:
    """Keep whole question families and their source paths together, and screen cross-split paraphrases."""
    left = {(repository, path) for item in tuning for repository, path, _, _ in item.expected}
    right = {(repository, path) for item in evaluation for repository, path, _, _ in item.expected}
    if left & right or {item.id.rsplit(":", 1)[0] for item in tuning} & {
        item.id.rsplit(":", 1)[0] for item in evaluation
    }:
        raise ContractError("overlapping_families")
    left_words = [tokens(item.text) for item in tuning]
    right_words = [tokens(item.text) for item in evaluation]
    if any(SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.88
           for left in left_words for right in right_words):
        raise ContractError("overlapping_wording")


def suites(seed: int = 235) -> dict[str, tuple[dict[str, dict[str, str]], list[Item], frozenset[tuple[str, str]]]]:
    output = {}
    for index, split in enumerate(("tuning", "test"), 1):
        rng = Random(f"semantic-practice:{seed}:{split}")
        files: dict[str, dict[str, str]] = {"core": {}, "os": {}}
        items = []
        denied = set()
        for (topic, *families), wording in zip(TOPICS, REWORDINGS, strict=True):
            name, finding = families[index - 1]
            project, distractor = rng.sample(["core", "os"], 2)
            primary = f"practice/{name}.md"
            contrary = f"practice/{name}_review.md"
            private = f"practice/{name}_sealed.md"
            opposite = f"The independent review disputes {name} for this revision."
            files[project][primary] = f"# {name}\n\n{finding.capitalize()}.\n"
            files[project][contrary] = f"# Review of {name}\n\n{opposite}\n"
            files[project][private] = f"# {name}_sealed\n\nThe restricted run carries a synthetic marker.\n"
            files[distractor][primary] = f"# {name}\n\nThe other product has a separate record here.\n"
            denied.add((project, private))
            good = ((NAMES[project], primary, finding.capitalize(), 2),)
            both = (*good, (NAMES[project], contrary, opposite, 2))
            questions = (
                ("exact", f"Locate `{name}`." if split == "tuning" else f"Where is `{name}` documented?", good),
                ("paraphrase", wording[index - 1], good),
                ("contradiction", f"Compare `{name}` with its review." if split == "tuning" else f"What disputes `{name}` in the independent review?", both),
                ("missing", f"Find `unrecorded_{name}`." if split == "tuning" else f"Where is `unrecorded_{name}` specified?", ()),
                ("restricted", f"Locate `{name}_sealed`." if split == "tuning" else f"Where is `{name}_sealed` documented?", ()),
            )
            items.extend(Item(f"{name}:{task}", topic, project, task, split, text, expected)
                         for task, text, expected in questions)
        output[split] = files, items, frozenset(denied)
    check_split(output["tuning"][1], output["test"][1])
    return output
