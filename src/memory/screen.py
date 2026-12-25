"""Refuse text that must never become memory. A pass here is not approval."""

import re
from collections.abc import Collection

from fzkml_common import ContractError, sha256

MAX_CHARACTERS = 8000
_LOG = re.compile(
    r"^\s*(\x1b\[|##\[[a-z]+\]|::(error|warning|group|debug)\b|\[?\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d"
    r"|Traceback \(most recent call last\):|npm ERR!|error\[E\d{4}\]:)"
)
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b"
    r"|\bxox[abp]-[A-Za-z0-9-]{10,}"
)


def screen(text: str, held_out: Collection[str]) -> None:
    """``held_out`` holds digests of evaluation tasks and answers, never the text itself.

    Digests are compared with the whole text and each paragraph and line of it, after trimming.
    A reworded copy gets through, so the reviewer must look for one.
    """
    if not text.strip() or len(text) > MAX_CHARACTERS:
        raise ContractError("content_size")
    if "\x1b" in text or sum(bool(_LOG.match(line)) for line in text.splitlines()) >= 2:
        raise ContractError("raw_log")
    if _SECRET.search(text):
        raise ContractError("credential")
    parts = {text, *re.split(r"\n\s*\n", text), *text.split("\n"), *text.splitlines()}
    if any(sha256(part.strip().encode()) in held_out for part in parts):
        raise ContractError("held_out_task")
