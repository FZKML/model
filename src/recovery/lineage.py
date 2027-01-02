"""Which source each recovered row rests on, and what is left when a source is withdrawn or lost."""

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from fzkml_common import ContractError

from .batches import BATCH_REASONS, DIGEST, History

STANDINGS = ("supported", "contested", "unsupported", "not_recorded")
AVAILABLE = ("present", "changed", "unreadable", "missing", "not_checked")


def standing(history: History) -> dict[tuple[str, str, str], str]:
    """How well each row is supported now.

    ``contested`` means that another source still in force says something else. ``not_recorded`` is a row
    from before sources were kept: once anything is withdrawn, nobody can say what it rests on.
    """
    live = history.live()
    disputed = {
        (row["namespace"], row["table"], row["key"])
        for row in history.conflicts
        if row["code"] == "content_changed" and ("batch" not in row or row["batch"] in live)
    }
    found = {}
    for at in sorted(history.rows):
        batches = history.support.get(at, set())
        if batches & live:
            found[at] = "contested" if at in disputed else "supported"
        else:
            found[at] = "unsupported" if batches else "not_recorded"
    return found


def withdraw(history: History, digest: str, reason: str) -> dict[str, list[tuple[str, str, str]]]:
    """Take back a batch, or a whole package. Names the rows that change. Nothing is deleted.

    A batch that also came in another package still stands after one of the two is withdrawn.

    A row whose sources are all withdrawn stays as ``unsupported``. A rival value never takes its place:
    a person decides, as with every conflict.
    """
    if reason not in BATCH_REASONS:
        raise ContractError("unknown_reason")
    before = standing(history)
    if digest in history.sources:
        history.sources[digest]["withdrawn"] = history.sources[digest]["withdrawn"] or reason
    elif any(digest in source["packages"] for source in history.sources.values()):
        history.refused.setdefault(digest, reason)  # a new batch cut from it is refused too
    else:
        raise ContractError("unknown_source")
    after = standing(history)
    return {
        "lost_support": [at for at in after if after[at] == "unsupported" and before[at] != "unsupported"],
        "no_longer_contested": [at for at in after if before[at] == "contested" and after[at] == "supported"],
        "cannot_tell": [at for at in after if after[at] == "not_recorded"],
    }


def source_report(
    history: History,
    expected: Mapping[str, int],
    listed: Iterable[str] = (),
    seen: Mapping[str, str] | None = None,
    *,
    namespace: str | None = None,
) -> dict[str, Any]:
    """Counts of what is there, what is missing and what rests on it. Holds no name, key or digest.

    ``expected`` has the rows for each table that an earlier audit reported, ``listed`` the digests of all
    packages that should exist. ``seen`` says what a look at the store found for a package. A package nobody
    looked at counts as ``not_checked``, never as present.
    Pass ``namespace`` when the expected rows belong to one project. Package
    coverage still describes the full inventory used for the audit.
    """
    if namespace is not None and (not isinstance(namespace, str) or not namespace or namespace.strip() != namespace):
        raise ContractError("invalid_namespace")
    if any(not isinstance(table, str) or not table.strip() or type(count) is not int or count < 0
           for table, count in expected.items()):
        raise ContractError("invalid_expected_rows")
    seen = dict(seen or {})
    packages = set(listed) | {package for source in history.sources.values() for package in source["packages"]}
    if not all(DIGEST.fullmatch(digest) for digest in packages | set(seen)):
        raise ContractError("invalid_digest")
    if any(state not in AVAILABLE for state in seen.values()):
        raise ContractError("unknown_state")
    state = {digest: seen.get(digest, "not_checked") for digest in packages}
    absorbed = {package for source in history.sources.values() for package in source["packages"]}
    live = history.live()
    rows = {at: how for at, how in standing(history).items() if namespace is None or at[0] == namespace}
    good = {
        digest for digest in live
        if any(state[package] == "present" and package not in history.refused for package in history.sources[digest]["packages"])
    }
    checkable = sum(1 for at, how in rows.items() if how == "supported" and history.support[at] & good)
    tables = Counter(table for _, table, _ in rows)
    supported = Counter(at[1] for at, how in rows.items() if how == "supported")
    short = sum(1 for name, count in expected.items() if supported[name] < count)
    over = sum(1 for name, count in tables.items() if count > expected.get(name, 0))
    package_states = Counter(state.values())
    counts = Counter(rows.values())
    problems = {
        "packages_not_checked": package_states["not_checked"],
        "packages_missing": package_states["missing"],
        "packages_unreadable": package_states["unreadable"],
        "packages_changed": package_states["changed"],
        "packages_never_absorbed": len(packages - absorbed),
        "packages_not_in_list": len(set(seen) - packages),
        "batches_without_package": sum(not source["packages"] for source in history.sources.values()),
        "batches_withdrawn": len(history.sources.keys() - live),
        "packages_withdrawn": len(history.refused),
        "rows_contested": counts["contested"],
        "rows_unsupported": counts["unsupported"],
        "rows_not_recorded": counts["not_recorded"],
        "aliases_across_projects": sum(
            row["code"] == "cross_project_alias" and (namespace is None or row["namespace"] == namespace)
            for row in history.conflicts
        ),
        "tables_short": short,
        "tables_over": over,
        "nothing_expected": int(not expected),
    }
    return {
        "schema_version": "1.0.0",
        "status": "gaps" if any(problems.values()) else "complete",
        "packages": {name: package_states[name] for name in AVAILABLE},
        "rows": {name: counts[name] for name in STANDINGS} | {"checkable_now": checkable},
        "expected_rows": sum(expected.values()),
        "gaps": [{"code": code, "count": count} for code, count in sorted(problems.items()) if count],
    }
