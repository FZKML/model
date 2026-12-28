"""Admission fixtures (#18): a promotion and a removal."""

import tempfile

from memory_support import Library, key_of
from source_support import subject
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    with tempfile.TemporaryDirectory() as folder:
        lib = Library(folder)
        source = lib.permitted("alpha")
        candidate = lib.propose(source)
        admitted = lib.admit(candidate, source)
        copied = lib.memory.derive("embedding", [key_of(admitted)], b"synthetic vector", T1)
        derived = lib.ledger.head("admission.derivation", copied)
        body = {"target": subject(source), "reason": "rights"}
        other = key_of(lib.admit(lib.propose(source, text="The opposite."), source))
        dispute = lib.memory.dispute(key_of(admitted), other, T1)
        withdrawal = lib.signed_by("owner", "admission.withdrawal", "policy_owner", body, "synthetic:withdrawal")
        state = lib.look(T1)
        lib.memory.withdraw(withdrawal, T1)
        purge = lib.memory.purge(T1)
        lib.close()
    text = copy(candidate)
    text["payload"]["text"] = "Synthetic."
    alone = copy(admitted)
    alone["payload"]["reviewer"] = None
    vague = copy(withdrawal["record"])
    vague["payload"]["target"] = "everything"
    alone_ = copy(dispute)
    alone_["payload"]["second"] = None
    branch = copy(state)
    branch["payload"]["commit"] = "main"
    return {
        "valid/repository-state.json": encode(state),
        "invalid/schema_violation--state-of-a-branch-name.json": encode(reseal(branch)),
        "valid/dispute.json": encode(dispute),
        "invalid/schema_violation--dispute-with-nobody.json": encode(reseal(alone_)),
        "valid/candidate.json": encode(candidate),
        "valid/admission.json": encode(admitted),
        "valid/derivation.json": encode(derived),
        "valid/withdrawal.json": encode(withdrawal["record"]),
        "valid/purge.json": encode(purge),
        "invalid/unknown_field--candidate-with-text.json": encode(reseal(text)),
        "invalid/schema_violation--no-reviewer.json": encode(reseal(alone)),
        "invalid/schema_violation--vague-target.json": encode(reseal(vague)),
    }
