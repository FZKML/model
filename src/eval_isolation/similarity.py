"""Find reworded or leaked text. Deterministic, and deliberately quick to suspect."""

import base64
import html
import re
import unicodedata
from urllib.parse import unquote

SPAN = 5
THRESHOLD_PERCENT = 40


def words(text: str) -> list[str]:
    # Full-width and other compatibility letters read the same, so they count as the same.
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def _spans(text: str) -> set[tuple[str, ...]]:
    found = words(text)
    return {tuple(found[index : index + SPAN]) for index in range(max(1, len(found) - SPAN + 1))}


def similarity(a: str, b: str) -> int:
    """Percent of the shorter text's five-word spans that also occur in the other."""
    left, right = _spans(a), _spans(b)
    if () in left | right:
        return 0
    return 100 * len(left & right) // min(len(left), len(right))


def near_duplicate(a: str, b: str) -> bool:
    return similarity(a, b) >= THRESHOLD_PERCENT


def _squeezed(text: str) -> str:
    return "".join(words(text))


def telling(text: str) -> bool:
    """Whether a text is long enough that finding it elsewhere is no coincidence."""
    return len(_squeezed(text)) >= 16


def _unescaped(text: str) -> str:
    """Undo the escapes that logs, web pages and JSON add by themselves."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda found: chr(int(found[1], 16)), text)
    return html.unescape(unquote(text, errors="replace"))


def carries(text: str, secret: str) -> bool:
    """Whether ``text`` holds ``secret`` as written, respaced, recased, reversed, escaped, or in hex or base64."""
    wanted = _squeezed(secret)
    if not wanted:
        return False
    for form in {_squeezed(text), _squeezed(_unescaped(text))}:
        if wanted in form or (telling(secret) and wanted[::-1] in form):
            return True
    raw = secret.encode()
    if raw.hex() in text.casefold():
        return True
    joined = re.sub(r"\s", "", text)
    for shift in range(3):
        # Base64 depends on the position modulo three. Compare the part that does not.
        coded = base64.b64encode(b"\0" * shift + raw).decode().rstrip("=")
        core = coded[(0, 2, 3)[shift] : len(coded) - 1]
        if len(core) >= 12 and (core in joined or core.translate(_URL_SAFE) in joined):
            return True
    return False


_URL_SAFE = str.maketrans("+/", "-_")
