"""Read one checker's printed answer. Text only: nothing here starts a checker.

Each reader accepts the exact shapes it knows. Any other text is an ``error``, never a success.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from fzkml_common import ContractError

Assumption = tuple[str, str]  # name, kind


@dataclass(frozen=True)
class Reading:
    result: str
    assumptions: tuple[Assumption, ...] = ()
    # Whether the output says which statement it answers.
    names_statement: bool = False
    # Whether the tool prints every assumption by itself.
    complete: bool = False


ERROR = Reading("error")


def _lean(name: str, text: str) -> Reading:
    """``#print axioms NAME``."""
    if "(deterministic) timeout" in text:
        return Reading("timeout")
    if re.search(r"\berror\b", text):
        return ERROR
    quoted = re.escape(f"'{name}'")
    if re.fullmatch(rf"{quoted} does not depend on any axioms", text):
        return Reading("proved", (), True, True)
    found = re.fullmatch(rf"{quoted} depends on axioms: \[([^\[\]]+)\]", text)
    if not found:
        return ERROR
    names = [item.strip() for item in found[1].split(",")]
    if not all(re.fullmatch(r"\S+", item) for item in names):
        return ERROR

    def kind(item: str) -> str:
        if item == "sorryAx":
            return "admitted"
        native = ("Lean.ofReduceBool", "Lean.ofReduceNat", "Lean.trustCompiler")
        return "native_evaluation" if item in native or "_native" in item else "axiom"

    return Reading("proved", tuple((item, kind(item)) for item in names), True, True)


def _rocq(_: str, text: str) -> Reading:
    """``Print Assumptions NAME.`` The output does not repeat the name.

    An ``Admitted`` lemma is printed like any other axiom, so only the allow-list can catch it.
    """
    if text == "Closed under the global context":
        return Reading("proved", (), False, True)
    head, _, body = text.partition("\n")
    if head != "Axioms:" or not body:
        return ERROR
    names = []
    for line in body.split("\n"):
        found = re.match(r"([\w.']+)\s*(?::|$)", line)
        if found:
            names.append(found[1])
        elif not names or not re.match(r"\s+\S", line):  # An indented line continues a type.
            return ERROR
    return Reading("proved", tuple((item, "axiom") for item in names), False, True)


def _isabelle(_: str, text: str) -> Reading:
    """``thm_oracles NAME``. It lists oracles only; axiomatizations must be declared."""
    found = re.fullmatch(r"oracles:((?:\s+[\w.]+)*)", text)
    if not found:
        return ERROR
    return Reading(
        "proved",
        tuple(
            (item, "admitted" if item.split(".")[-1] == "skip_proof" else "axiom")
            for item in found[1].split()
        ),
    )


def _verus(_: str, text: str) -> Reading:
    """The summary line. It counts ``assume``, ``admit`` and trusted bodies as verified."""
    if re.search(r"Resource limit \(rlimit\) exceeded", text):
        return Reading("timeout")
    found = re.fullmatch(r"verification results:: (\d+) verified, (\d+) errors", text)
    if not found:
        return ERROR
    if int(found[2]):
        return Reading("failed")
    return Reading("proved") if int(found[1]) else ERROR  # Nothing was checked.


def _smt(_: str, text: str) -> Reading:
    """One ``check-sat`` answer, with an optional reason for ``unknown``."""
    first, _, rest = text.partition("\n")
    if first == "unknown":
        if not rest:
            return Reading("unknown")
        reason = re.fullmatch(r'\(:reason-unknown "([^"\n]*)"\)', rest)
        if not reason:
            return ERROR
        return Reading("timeout" if reason[1] in ("timeout", "canceled") else "unknown")
    if rest and first == "sat":
        return Reading("refuted") if rest.startswith("(") and "(error" not in rest else ERROR
    if rest:
        return ERROR
    return {"unsat": Reading("no_counterexample"), "sat": Reading("refuted"), "timeout": Reading("timeout")}.get(
        first, ERROR
    )


_READERS: dict[str, Callable[[str, str], Reading]] = {
    "lean": _lean, "rocq": _rocq, "isabelle": _isabelle, "verus": _verus, "smt": _smt,
}


def read(
    tool: str, name: str, text: str, *, declared: Iterable[Assumption] | None = None
) -> Reading:
    """``declared`` lists assumptions found by reading the source: Isabelle axiomatizations, Verus
    ``assume`` and ``external_body``, SMT assertions beyond the query. ``None`` means nobody looked.
    """
    if tool not in _READERS:
        raise ContractError("unknown_tool")
    found = _READERS[tool](name, text.strip().replace("\r\n", "\n"))
    extra = tuple(declared or ())
    return Reading(
        found.result,
        tuple(sorted({*found.assumptions, *extra})),
        found.names_statement,
        found.complete or declared is not None,
    )
