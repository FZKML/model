"""Metadata-only executor for preregistered synthetic training runs."""

from .federated import federated_round
from .manifest import StudyInputs, run_record
from .runner import LiveSnapshot, Runner, ScriptedTrainer

__all__ = ["LiveSnapshot", "Runner", "ScriptedTrainer", "StudyInputs", "federated_round", "run_record"]
