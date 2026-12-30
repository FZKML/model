"""What each family may claim, which evidence it needs, and what no checker here can ever show."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from . import checkers
from .checkers import Checked, Inputs


@dataclass(frozen=True)
class Recipe:
    run: Callable[[Inputs], list[Checked]]
    subject: Callable[[Inputs], tuple[str, str | None]]
    roles: dict[str, tuple[str, int, int]]
    """Evidence role: record kind, fewest, most."""
    claims: tuple[str, ...]
    """What a checker can support, strongest first."""
    never: dict[str, str]
    """What nothing here can support, and what it would take."""
    limitations: tuple[str, ...]
    settings: tuple[str, ...] = ()
    """What only the host may supply."""
    target: bool = False
    computes: frozenset[str] = field(default_factory=frozenset)
    """Pure calculations allowed for this family. They need no evidence."""


RECIPES: dict[str, Recipe] = {
    "finite_field_arithmetic": Recipe(
        run=checkers.arithmetic, subject=checkers.implementation,
        roles={"suite": ("conformance.suite", 1, 1), "run": ("conformance.run", 1, 4)},
        claims=("agrees_on_all_named_cases", "reported_verification_agrees_on_named_cases", "computed_value"),
        never={
            "correct_for_all_inputs": "a_proof_over_the_whole_domain",
            "implementation_proved": "a_reviewed_correspondence",
        },
        limitations=("Named cases only. Agreement on cases is no proof for other inputs.",),
        computes=frozenset({"round", "local_update", "reconstruct"}),
    ),
    "proof_obligation": Recipe(
        run=checkers.proof, subject=checkers.specified,
        roles={
            "statement": ("formal.statement", 1, 1), "receipt": ("formal.receipt", 1, 4),
            "graph": ("spec_graph.graph", 1, 1), "correspondence": ("formal.correspondence", 0, 1),
        },
        settings=("proof", "library_lock", "target"),
        claims=("correspondence_argued", "theorem_checked", "no_counterexample_in_range"),
        never={
            "implementation_proved": "an_accepted_correspondence_review_and_compiled_artifact",
            "zero_knowledge": "a_privacy_argument_and_review",
            "protocol_secure": "a_security_argument_and_review",
        },
        limitations=(
            "The receipt formats admit mock receipts only.",
            "A checked theorem is about its statement. Whether the statement describes the code is separate.",
        ),
    ),
    "cryptographic_assumption": Recipe(
        run=checkers.claims, subject=checkers.claimed,
        roles={"graph": ("claim.graph", 1, 1)}, target=True,
        claims=("supported_under_assumptions", "reproduced", "observed", "stated"),
        never={
            "assumption_proved": "nothing_known",
            "shown_by_tests": "an_analysis_or_proof",
            "protocol_secure": "a_security_argument_and_review",
        },
        limitations=(
            "An assumption stays an assumption, however many runs pass.",
            "The graph trusts the method that is recorded for each piece of evidence.",
        ),
    ),
    "federated_experiment": Recipe(
        run=checkers.experiment, subject=checkers.registered,
        roles={"registration": ("experiment.registration", 1, 1), "run": ("experiment.run", 1, 96)},
        claims=("better_as_registered", "not_worse_as_registered", "worse_as_registered", "no_difference_shown"),
        never={
            "arms_equal": "an_equivalence_margin_registered_before_the_runs",
            "holds_for_real_participants": "an_approved_study_with_real_participants",
            "private_training": "a_privacy_case",
        },
        limitations=("Synthetic experiments only, for one contrast of two arms.",),
    ),
    "secure_aggregation": Recipe(
        run=checkers.aggregation, subject=checkers.implementation,
        roles={
            "suite": ("conformance.suite", 1, 1), "run": ("conformance.run", 1, 4),
            "case": ("observer.case", 0, 1),
        },
        claims=("claimed_observers_see_no_share_sum", "sum_correct_on_named_cases", "computed_value"),
        never={
            "output_is_private": "an_accounted_release",
            "differentially_private": "a_mechanism_and_an_accountant",
            "hiding_proved": "a_reviewed_reduction_to_a_stated_assumption",
        },
        limitations=(
            "Aggregation hides single inputs. The sum itself can still reveal a person.",
            "Who sees what is taken from the declared views.",
        ),
        computes=frozenset({"decode_sum", "reconstruct"}),
    ),
    "differential_privacy": Recipe(
        run=checkers.privacy_case, subject=checkers.privacy_source,
        roles={"case": ("observer.case", 1, 1)},
        claims=("accounting_consistent", "computed_value"),
        never={
            "system_is_private": "an_independent_privacy_review_and_a_runtime_record",
            "noise_is_implemented": "evidence_from_the_running_system",
        },
        limitations=("Only discrete Laplace noise with basic composition is modelled.",),
        computes=frozenset({"log_ratio_upper"}),
    ),
    "rust_safety": Recipe(
        run=checkers.unsafe_change, subject=checkers.inventoried,
        roles={
            "base": ("unsafe.inventory", 1, 1), "head": ("unsafe.inventory", 1, 1),
            "context": ("unsafe.context", 0, 1), "review": ("unsafe.review", 0, 8),
        },
        settings=("authors",),
        claims=("no_unsafe_change", "sites_independently_reviewed", "sites_inventoried"),
        never={
            "code_is_sound": "an_argument_for_every_site_that_a_qualified_person_accepts",
            "memory_safe": "an_argument_for_every_site_that_a_qualified_person_accepts",
        },
        limitations=("The inventory lists sites. It judges none of them.",),
    ),
    "kernel_isolation": Recipe(
        run=checkers.isolation, subject=checkers.booted,
        roles={
            "run": ("machine.evidence", 1, 1), "observation": ("isolation.observation", 0, 32),
            "specification": ("isolation.specification", 0, 1),
        },
        target=True,
        claims=("control_independently_verified", "control_demonstrated", "kernel_entered"),
        never={
            "kernel_isolates": "every_control_independently_verified_on_hardware",
            "holds_on_hardware": "a_measured_board_and_its_own_controls",
        },
        limitations=(
            "One control on one kernel and machine. A boot shows no isolation.",
            "An emulator says nothing about a physical board.",
        ),
    ),
    "native_parity": Recipe(
        run=checkers.parity, subject=checkers.upstream,
        roles={
            "hosted": ("native.run", 1, 1), "native": ("native.run", 1, 4),
            "machine": ("machine.evidence", 1, 4),
        },
        claims=("equal_on_this_case", "differs_on_this_case"),
        never={
            "native_verified": "a_whole_plan_with_repeats_and_independent_acceptance",
            "independently_confirmed": "a_second_implementation_by_someone_else",
            "holds_on_hardware": "a_run_on_a_measured_board",
        },
        limitations=("One case. Equal results from two builds of one program are no independent check.",),
    ),
}
