"""Archive and tree paths. Anything two extractors could read differently is refused."""

import re
import unicodedata
from collections.abc import Iterable

from fzkml_common import ContractError

_CONTROL_OR_AMBIGUOUS = re.compile(r'[\x00-\x1f\x7f-\x9f\\:*?"<>|]')
# Invisible and direction-changing characters make two different paths look the same.
_HIDDEN = {"Cf", "Cn", "Co", "Cs", "Zl", "Zp"}
# Default-ignorable characters outside those categories: joiners, fillers, variation selectors.
_IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)
# Windows device names, which also apply before an extension or trailing spaces.
_RESERVED = re.compile(
    r"(?i)(con|prn|aux|nul|conin\$|conout\$|clock\$|(com|lpt)[0-9\u00b9\u00b2\u00b3]) *(\..*)?\Z"
)


def member_path(raw: str) -> str:
    """Return the path unchanged if it is already normal, or refuse it. Never repairs."""
    problem = (
        not raw
        or len(raw) > 1024
        or bool(_CONTROL_OR_AMBIGUOUS.search(raw))
        or bool(_IGNORABLE.search(raw))
        or unicodedata.normalize("NFC", raw) != raw
        or any(unicodedata.category(character) in _HIDDEN for character in raw)
        or any(
            part in ("", ".", "..") or part != part.strip() or part.endswith(".")
            or bool(_RESERVED.match(part))
            for part in raw.split("/")
        )
    )
    if problem:
        raise ContractError("ambiguous_path")
    return raw


def _fold(path: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFKC", path).casefold())


def check_members(paths: Iterable[str]) -> list[str]:
    """Check a whole archive listing of files, including collisions between members."""
    listed = [member_path(path) for path in paths]
    files = {_fold(path) for path in listed}
    if len(files) != len(listed):
        raise ContractError("ambiguous_path", "collision")
    for path in files:
        parts = path.split("/")
        if any("/".join(parts[:end]) in files for end in range(1, len(parts))):
            raise ContractError("ambiguous_path", "file used as directory")
    return listed
