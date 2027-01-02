"""Read-only boundary for a future authorized register provider."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from fzkml_common import ContractError
from trust_boundary import Authority

from .confirmation import Confirmed, confirm
from .plan import check_profile
from .snapshot import Register, SheetPage, compare_layout, read_register


@dataclass(frozen=True)
class BoundPage:
    register_id: str
    page: SheetPage


@dataclass(frozen=True)
class ReadLimits:
    pages: int = 1024
    rows: int = 50_000
    cells: int = 1_000_000
    utf8_bytes: int = 32 << 20


class RegisterReader(Protocol):
    """The provider must pin the revision and restrict requests to the confirmed tabs."""

    def pages(self, register_id: str, version: int, tabs: tuple[str, ...]) -> Iterable[BoundPage]: ...


def read_confirmed_register(
    profile: dict[str, Any], authority: Authority, statement: Any, reader: RegisterReader, *,
    authorize: Callable[[Confirmed, tuple[str, ...], str], bool], clock: Callable[[], str],
    limits: ReadLimits = ReadLimits(),
) -> Register:
    """Return a complete snapshot after live confirmation and separately authorized reads."""
    check_profile(profile)
    if any(type(n) is not int or n < 1 for n in (limits.pages, limits.rows, limits.cells, limits.utf8_bytes)):
        raise ContractError("invalid_read_limits")
    tabs = tuple(profile["tabs"])
    allowed_tabs = set(tabs)

    def permitted() -> Confirmed:
        now = clock()
        confirmation = confirm(authority, statement, profile, now)
        if authorize(confirmation, tabs, now) is not True:
            raise ContractError("register_read_denied")
        return confirmation

    pinned = permitted()

    def require_pinned() -> None:
        if permitted() != pinned or tuple(profile["tabs"]) != tabs:
            raise ContractError("snapshot_changed")

    stream = iter(reader.pages(pinned.register_id, pinned.version, tabs))
    received = []
    rows = cells = size = 0
    while True:
        require_pinned()
        try:
            bound = next(stream)
        except StopIteration:
            break
        require_pinned()
        if not isinstance(bound, BoundPage) or not isinstance(bound.page, SheetPage):
            raise ContractError("invalid_snapshot_page")
        page = bound.page
        if (bound.register_id != pinned.register_id or type(page.version) is not int
                or page.version != pinned.version):
            raise ContractError("snapshot_changed")
        if not isinstance(page.tab, str) or page.tab not in allowed_tabs:
            raise ContractError("unexpected_tab")
        if (type(page.start) is not int or type(page.total) is not int or page.start < 0
                or not isinstance(page.header, tuple) or not isinstance(page.rows, tuple)
                or page.start + len(page.rows) > page.total):
            raise ContractError("invalid_snapshot_page")
        rows += len(page.rows)
        if len(received) >= limits.pages or rows > limits.rows or page.total > limits.rows:
            raise ContractError("snapshot_limit")
        for line in (page.header, *page.rows):
            if not isinstance(line, tuple):
                raise ContractError("invalid_snapshot_page")
            cells += len(line)
            if cells > limits.cells:
                raise ContractError("snapshot_limit")
            for value in line:
                if not isinstance(value, str):
                    raise ContractError("wrong_type_in_register")
                if len(value) > limits.utf8_bytes - size:
                    raise ContractError("snapshot_limit")
                try:
                    size += len(value.encode("utf-8"))
                except UnicodeEncodeError:
                    raise ContractError("wrong_type_in_register") from None
                if size > limits.utf8_bytes:
                    raise ContractError("snapshot_limit")
        received.append(page)
    require_pinned()
    snapshot = read_register(pinned.register_id, profile, received)
    if not compare_layout(profile, snapshot)["same"]:
        raise ContractError("incomplete_snapshot")
    require_pinned()
    return snapshot
