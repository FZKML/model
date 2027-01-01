"""Run a deterministic metadata-only trainer, with a replayable checkpoint chain."""

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from threading import RLock

from fzkml_common import ContractError, Record, parse_time, reference, seal

from .federated import check_round
from .manifest import CHARGES, StudyInputs, digest, pin, rebuild, synthetic

CHECKPOINT = "specialization.training_checkpoint"
REPORT = "specialization.training_report"


@dataclass(frozen=True)
class LiveSnapshot:
    """Trusted input to the synthetic rehearsal. It cannot grant real training rights."""

    at: str
    epoch: int
    dataset: str
    base: str
    tokenizer: str
    template: str
    runtime: str
    rights: frozenset[str]
    revoked: frozenset[str] = frozenset()
    stopped: bool = False


@dataclass(frozen=True)
class ScriptedTrainer:
    """Recorded resource costs only. Imports no training framework and runs no model."""

    charges: Sequence[Mapping[str, int]]

    def fingerprint(self) -> str:
        return pin([dict(step) for step in self.charges])


class Runner:
    def __init__(
        self, record: Record, inputs: StudyInputs, trainer: ScriptedTrainer, live: Callable[[], LiveSnapshot],
        *, checkpoints: Sequence[Record] = (), expected_head: str | None = None,
        rounds: Mapping[str, Record] | None = None,
    ) -> None:
        if type(trainer) is not ScriptedTrainer:
            raise ContractError("training_live_backend_refused")
        self._record = deepcopy(record)
        self._schedule, self._rights = rebuild(self._record, inputs)
        if (not isinstance(trainer.charges, (list, tuple)) or len(trainer.charges) != len(self._schedule)
                or any(not isinstance(step, Mapping) for step in trainer.charges)):
            raise ContractError("training_script_mismatch")
        self._charges = [dict(step) for step in trainer.charges]
        self._body = self._record["payload"]
        self._pinned = {
            digest(self._record), self._body["protocol"], self._body["split"], self._body["dataset"],
            *(self._body[key] for key in ("base", "tokenizer", "template", "runtime", "evaluation_protocol", "exposure_snapshot")),
        }
        if self._body["federated"] is not None:
            self._pinned.add(self._body["federated"]["oracle"])
        if pin(self._charges) != self._body["script"]:
            raise ContractError("training_script_mismatch")
        for step in self._charges:
            if (set(step) != set(CHARGES) or any(type(value) is not int or value < 0 for value in step.values())
                    or step["tokens"] == 0):
                raise ContractError("training_script_usage")
        self._lock = RLock()
        self._live = live
        self._checkpoints: list[Record] = []
        self._last_failure: str | None = None
        if len(checkpoints) > len(self._schedule):
            raise ContractError("training_checkpoint_chain")
        self._restore(checkpoints, expected_head, {} if rounds is None else rounds)
        self._checkpoint_rights(self._current())

    @property
    def checkpoints(self) -> tuple[Record, ...]:
        """Copies of the canonical prefix. The caller persists the head alongside it."""
        with self._lock:
            return tuple(deepcopy(self._checkpoints))

    @property
    def head(self) -> str | None:
        with self._lock:
            return digest(self._checkpoints[-1]) if self._checkpoints else None

    def _current(self) -> LiveSnapshot:
        return self._check_snapshot(self._live())

    def _check_snapshot(self, state: LiveSnapshot) -> LiveSnapshot:
        if (type(state) is not LiveSnapshot or type(state.epoch) is not int or type(state.at) is not str
                or type(state.rights) is not frozenset or type(state.revoked) is not frozenset):
            raise ContractError("training_live_state")
        if state.stopped:
            raise ContractError("training_stopped")
        run_env = self._record["envelope"]
        self._window(state.at)
        if state.epoch != run_env["policy_epoch"]:
            raise ContractError("training_policy_changed")
        if state.dataset != self._body["dataset"]:
            raise ContractError("training_dataset_changed")
        if any(getattr(state, name) != self._body[name] for name in ("base", "tokenizer", "template", "runtime")):
            raise ContractError("training_model_changed")
        if self._pinned & state.revoked:
            raise ContractError("training_evidence_revoked")
        for row in self._rights:
            if row["source"] in state.revoked or row["artifact"] in state.revoked or row["content"] in state.revoked:
                raise ContractError("training_source_withdrawn")
            if row["decision"] not in state.rights or row["decision"] in state.revoked or state.at >= row["expires_at"]:
                raise ContractError("training_rights_unavailable")
        return state

    def _window(self, at: str) -> None:
        if not parse_time(self._record["envelope"]["created_at"]) <= parse_time(at) < parse_time(self._body["until"]):
            raise ContractError("training_outside_window")

    def _next(self, at: str, round_record: Record | None) -> Record:
        self._window(at)
        offset = len(self._checkpoints)
        if offset == len(self._schedule):
            raise ContractError("training_complete")
        if (round_record is None) != (self._body["federated"] is None):
            raise ContractError("training_round_required")
        if round_record is not None:
            check_round(self._record, round_record, offset + 1, at)
        previous = self._checkpoints[-1] if self._checkpoints else None
        if previous is not None and at < previous["envelope"]["created_at"]:
            raise ContractError("training_checkpoint_time")
        before = previous["payload"] if previous is not None else {
            "usage": dict.fromkeys(CHARGES, 0), "model_state": self._body["base"],
            "optimizer_state": pin(self._body["config"]["optimizer"]), "rng_state": pin(self._body["seed"]),
        }
        charge = self._charges[offset]
        run = self._body
        if charge["tokens"] > run["config"]["batch_size"] * run["config"]["sequence_tokens"]:
            raise ContractError("training_batch_tokens_exceeded")
        usage = {name: (max(before["usage"][name], charge[name]) if name == "memory_bytes"
                        else before["usage"][name] + charge[name]) for name in CHARGES}
        if any(value > run["budget"][name] for name, value in usage.items()):
            raise ContractError("training_budget_exceeded")
        batch = pin(self._schedule[offset])
        round_digest = None if round_record is None else digest(round_record)
        env = self._record["envelope"]
        inputs = [reference("run", self._record)]
        if previous is not None:
            inputs.append(reference("previous_checkpoint", previous))
        if round_record is not None:
            inputs.append(reference("federated_round", round_record))
        return seal(
            kind=CHECKPOINT, subject_id=env["subject"]["id"], purpose="synthetic_test",
            actor={"id": "producer:scripted_training", "role": "producer"},
            policy_epoch=env["policy_epoch"], created_at=at, outcome="NO_DECISION", reasons=["scripted_checkpoint"],
            inputs=inputs, payload={
                "schema_version": "1.0.0", "synthetic": True, "run": digest(self._record), "step": offset + 1,
                "previous": self.head, "batch": batch, "federated_round": round_digest, "usage": usage,
                "model_state": pin([before["model_state"], batch, before["optimizer_state"], round_digest]),
                "optimizer_state": pin([before["optimizer_state"], before["rng_state"], batch, charge]),
                "rng_state": pin([before["rng_state"], run["seed"], offset + 1]),
            },
        )

    def _restore(self, records: Sequence[Record], expected_head: str | None, rounds: Mapping[str, Record]) -> None:
        for record in records:
            synthetic(record, CHECKPOINT)
            evidence = record["payload"]["federated_round"]
            round_record = None
            if evidence is not None:
                round_record = rounds.get(evidence)
                if round_record is None:
                    raise ContractError("training_round_missing")
            expected = self._next(record["envelope"]["created_at"], round_record)
            if digest(record) != digest(expected):
                raise ContractError("training_checkpoint_chain")
            self._checkpoints.append(expected)
        if self.head != expected_head:
            raise ContractError("training_checkpoint_head_changed")

    def _checkpoint_rights(self, state: LiveSnapshot) -> None:
        for record in self._checkpoints:
            if digest(record) in state.revoked or record["payload"]["federated_round"] in state.revoked:
                raise ContractError("training_checkpoint_revoked")

    def step(self, *, expected_head: str | None, round_record: Record | None = None,
             interrupt_before_commit: bool = False) -> Record:
        """Publish a complete checkpoint or preserve the previous prefix."""
        with self._lock:
            if self.head != expected_head:
                raise ContractError("training_checkpoint_head_changed")
            try:
                record = self._advance(round_record, interrupt_before_commit)
            except ContractError as error:
                if error.code != "training_complete":
                    self._last_failure = error.code
                raise
            self._last_failure = None
            self._checkpoints.append(record)
            return deepcopy(record)

    def _advance(self, round_record: Record | None, interrupt_before_commit: bool) -> Record:
        before = self._current()
        self._checkpoint_rights(before)
        record = self._next(before.at, round_record)
        if interrupt_before_commit:
            raise ContractError("training_interrupted")
        current = self._current()
        self._checkpoint_rights(current)
        if current.at < before.at:
            raise ContractError("training_checkpoint_time")
        if round_record is not None and digest(round_record) in current.revoked:
            raise ContractError("training_round_revoked")
        return record

    def report(self) -> Record:
        """Report a dry-run status, never promote a checkpoint or serve it."""
        with self._lock:
            prior = self._checkpoints[-1] if self._checkpoints else None
            observation = self._live()
            if type(observation) is not LiveSnapshot:
                raise ContractError("training_live_state")
            state = "complete" if len(self._checkpoints) == len(self._schedule) else "interrupted"
            reasons = [] if self._last_failure is None else [self._last_failure]
            if self._last_failure is not None and self._last_failure != "training_interrupted":
                state = "failed"
            try:
                self._checkpoint_rights(self._check_snapshot(observation))
            except ContractError as error:
                state, reasons = "stopped", [error.code]
            env = self._record["envelope"]
            return seal(kind=REPORT, subject_id=env["subject"]["id"], purpose="synthetic_test",
                        actor={"id": "producer:scripted_training", "role": "producer"}, created_at=observation.at,
                        policy_epoch=env["policy_epoch"], outcome="NO_DECISION", reasons=["synthetic_only", *reasons],
                        inputs=[reference("run", self._record), *([] if prior is None else [reference("checkpoint", prior)])],
                        payload={"schema_version": "1.0.0", "synthetic": True, "authority": "NONE",
                                 "independent_acceptance": "NOT_OBTAINED", "training_authorization": "NOT_OBTAINED",
                                 "run": digest(self._record), "status": state, "reasons": reasons, "checkpoint": self.head,
                                 "committed_steps": len(self._checkpoints), "planned_steps": len(self._schedule),
                                 "usage": dict.fromkeys(CHARGES, 0) if prior is None else prior["payload"]["usage"],
                                 "route": "frozen_baseline", "baseline": self._body["baseline"]})
