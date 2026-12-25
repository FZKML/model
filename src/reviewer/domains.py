"""Which review domains a set of changed paths touches."""

from collections.abc import Iterable, Mapping
from pathlib import Path

from fzkml_common import ContractError, loads

_DATA = loads((Path(__file__).parent / "domains.json").read_bytes())

DOMAINS: frozenset[str] = frozenset(_DATA["domains"])

PathMap = Mapping[str, Mapping[str, list[str]]]
"""Repository, then path prefix, then domains. The longest matching prefix decides."""

REPOSITORIES: PathMap = _DATA["repositories"]


def required_domains(
    repository: str, paths: Iterable[str], maps: PathMap = REPOSITORIES
) -> frozenset[str]:
    """Domains that must be covered. An unmapped repository or path is refused, not guessed."""
    prefixes = maps.get(repository)
    if prefixes is None:
        raise ContractError("unmapped_repository")
    found: set[str] = set()
    for path in paths:
        if {"", ".", ".."} & set(path.removesuffix("/").split("/")):
            raise ContractError("unclassified_path")
        matching = [
            prefix for prefix in prefixes
            if path == prefix or (prefix.endswith("/") and path.startswith(prefix))
        ]
        if not matching:
            raise ContractError("unclassified_path")
        found.update(prefixes[max(matching, key=len)])
    return frozenset(found)
