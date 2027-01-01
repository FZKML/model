"""Which review domains a set of changed paths touches."""

from collections.abc import Iterable, Mapping
from pathlib import Path

from fzkml_common import ContractError, loads

_DATA = loads((Path(__file__).parent / "domains.json").read_bytes())

DOMAINS: frozenset[str] = frozenset(_DATA["domains"])
SPECIALTIES: Mapping[str, frozenset[str]] = {
    name: frozenset(domains) for name, domains in _DATA["specialties"].items()
}
"""Specialist topics and the review domains that cover each topic."""

PathMap = Mapping[str, Mapping[str, list[str]]]
"""Repository, then path prefix, then domains. The longest matching prefix decides."""

REPOSITORIES: PathMap = _DATA["repositories"]


def domains_of(repository: str, path: str, maps: PathMap = REPOSITORIES) -> frozenset[str]:
    """Domains of one path. An unmapped repository or path is refused, not guessed."""
    prefixes = maps.get(repository)
    if prefixes is None:
        raise ContractError("unmapped_repository")
    if {"", ".", ".."} & set(path.removesuffix("/").split("/")):
        raise ContractError("unclassified_path")
    matching = [prefix for prefix in prefixes if within(path, prefix)]
    if not matching:
        raise ContractError("unclassified_path")
    return frozenset(prefixes[max(matching, key=len)])


def within(path: str, prefix: str) -> bool:
    """A prefix that ends with a slash is a directory. Any other names one file."""
    return path == prefix or (prefix.endswith("/") and path.startswith(prefix))


def required_domains(
    repository: str, paths: Iterable[str], maps: PathMap = REPOSITORIES
) -> frozenset[str]:
    """Domains that must be covered for these paths."""
    if repository not in maps:
        raise ContractError("unmapped_repository")
    return frozenset().union(*(domains_of(repository, path, maps) for path in paths))
