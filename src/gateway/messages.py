"""Prompt parts with their labels. Text stays in memory and is never written to a record."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from fzkml_common import ContractError, canonical, sha256
from trust_boundary.labels import Label, join

ROLES = ("system", "user", "assistant")


@dataclass(frozen=True)
class Message:
    role: str
    text: str = field(repr=False)
    label: Label = Label()
    source: str | None = None
    """Identity (#8) of the source the text came from, if any."""


def messages_digest(messages: Sequence[Message]) -> str:
    return sha256(canonical([
        {
            "role": item.role, "text": item.text, "source": item.source,
            "data_class": item.label.data_class, "trusted": item.label.trusted,
        }
        for item in messages
    ]))


def check_messages(messages: Sequence[Message]) -> Label:
    for item in messages:
        if item.role not in ROLES:
            raise ContractError("unknown_role")
        # Retrieved or generated text may inform the model. It may not instruct it.
        if item.role == "system" and (not item.label.trusted or item.source is not None):
            raise ContractError("untrusted_instruction")
    return join(*(item.label for item in messages))
