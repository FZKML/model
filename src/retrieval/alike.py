"""A word list for questions that use other words than the text. A person wrote it; no model is involved."""

import json
from collections.abc import Collection
from pathlib import Path

from fzkml_common import ContractError

from .rank import tokens

LIST = Path(__file__).with_name("alike-1.0.0.json")


def load(path: Path = LIST) -> dict[str, tuple[str, ...]]:
    """For each word, the others in its groups, in the form in which the index holds them."""
    try:
        groups = json.loads(path.read_text())["groups"]
        if not all(isinstance(word, str) for group in groups for word in group):
            raise ContractError("malformed_word_list")
    except (KeyError, TypeError, ValueError):
        raise ContractError("malformed_word_list") from None
    return alike(groups)


def alike(groups: Collection[Collection[str]]) -> dict[str, tuple[str, ...]]:
    found: dict[str, set[str]] = {}
    for group in groups:
        words = {token for word in group for token in tokens(word)}
        for word in words:
            found.setdefault(word, set()).update(words - {word})
    return {word: tuple(sorted(others)) for word, others in sorted(found.items())}

