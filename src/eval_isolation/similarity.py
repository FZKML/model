"""Find reworded or leaked text. Deterministic, and deliberately quick to suspect."""

import base64
import codecs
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


# Cyrillic, Greek and phonetic letters, and digits, that look like a Latin letter. Both sides are folded, so i, l and 1 become one.
_ALIKE = str.maketrans({sign: latin for latin, signs in {
    "a": "\u0430\u03b1\u0251", "b": "\u0432\u03b2", "c": "\u0441\u03f2", "d": "\u0501", "e": "\u0435\u03b5", "g": "\u0261",
    "h": "\u043d\u04bb", "j": "\u0458", "k": "\u043a\u03ba", "l": "i1\u0456\u03b9\u0131", "m": "\u043c", "n": "\u03b7",
    "o": "0\u043e\u03bf", "p": "\u0440\u03c1", "q": "\u051b", "s": "\u0455", "t": "\u0442\u03c4", "u": "\u03c5",
    "v": "\u03bd", "w": "\u051d", "x": "\u0445\u03c7", "y": "\u0443",
}.items() for sign in signs})


def _folded(text: str) -> str:
    """Without accents, and with look-alike letters as one."""
    bare = "".join(sign for sign in unicodedata.normalize("NFKD", text) if not unicodedata.combining(sign))
    return _squeezed(bare).translate(_ALIKE)


def _numbered(text: str) -> str:
    """The text that a list of decimal character codes spells."""
    return "".join(chr(int(code)) for code in re.findall(r"\d+", text) if len(code) < 4 and 32 <= int(code) < 127)


def carries(text: str, secret: str) -> bool:
    """Whether ``text`` holds ``secret`` as written, or in one of the disguises that the README lists."""
    wanted = _squeezed(secret)
    if not wanted:
        return False
    plain = _squeezed(text)
    for form in {plain, _squeezed(_unescaped(text))}:
        if wanted in form or (telling(secret) and wanted[::-1] in form):
            return True
    raw = secret.encode()
    if telling(secret):
        # Short secrets would turn up by chance in these.
        if raw.hex() in _squeezed(re.sub(r"\\x|0x", " ", text)) or _folded(secret) in _folded(text) or codecs.encode(wanted, "rot13") in plain:
            return True
        if wanted in _squeezed(_numbered(text)):
            return True
        for shift in range(5):
            # Base32 depends on the position modulo five.
            coded = base64.b32encode(b"\0" * shift + raw).decode().rstrip("=")
            if coded[-(-shift * 8 // 5) : len(coded) - 1].casefold() in plain:
                return True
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
