"""Read an archive a second time, without its parser, to compare a listing with the source.

This never unpacks anything. It only walks headers whose sizes it checks first, and takes the digest
of bytes that are in the source as they are. An archive that would have to be unpacked cannot be
checked here, so it is refused. It shares names and the rule for nested archives with the parser, but
no code that reads an archive.
"""

import re
import struct
import zlib
from typing import Any

from fzkml_common import ContractError
from source_identity.paths import check_members

from .archives import describe
from .limits import Meter

_BLOCK = 512
_OCTAL = re.compile(rb"([0-7]{1,11})[ \0]+\Z")
_LOCAL = struct.Struct("<4s5H3L2H")
_CENTRAL = struct.Struct("<4s6H3L5H2L")
_END = struct.Struct("<4s4H2LH")
_UTF8 = 0x800
_ENCRYPTED = 0x1 | 0x40 | 0x2000
_KINDS = {0: None, 0o040000: True, 0o100000: False}
_UNICODE_PATH = 0x7075


class _Found:
    """Members seen so far, within the limits of the request."""

    def __init__(self, data: bytes, limits: dict[str, int], meter: Meter) -> None:
        self.data, self.limits, self.meter = data, limits, meter
        self.members: list[dict[str, Any]] = []
        self.files: list[str] = []
        self.directories: list[str] = []
        self.expanded = 0

    def add(self, name: bytes, offset: int, size: int, directory: bool) -> None:
        self.meter.tick()
        try:
            path = name.decode("utf-8")
        except UnicodeDecodeError:
            raise ContractError("ambiguous_encoding") from None
        if offset + size > len(self.data):
            raise ContractError("malformed_document", "size")
        if len(self.files) + len(self.directories) >= self.limits["members"]:
            raise ContractError("too_many_members")
        self.expanded += size
        if self.expanded > self.limits["expanded_bytes"]:
            raise ContractError("expansion_exceeded")
        if directory:
            if size:
                raise ContractError("malformed_document", "directory with content")
            self.directories.append(path.removesuffix("/"))
        else:
            self.files.append(path)
            self.members.append(describe(path, self.data[offset : offset + size], offset))

    def listing(self) -> list[dict[str, Any]]:
        names = self.files + self.directories
        if len(set(names)) != len(names):
            raise ContractError("duplicate_path")
        check_members([*self.files, *(f"{name}/-directory-marker-" for name in self.directories)])
        return sorted(self.members, key=lambda item: str(item["path"]))


def _text(field: bytes) -> bytes:
    """A name that ends at the first zero. Bytes after that zero would be seen by nobody."""
    name, _, rest = field.partition(b"\0")
    if rest.strip(b"\0"):
        raise ContractError("hidden_data")
    return name


def _number(field: bytes) -> int:
    found = _OCTAL.match(field)
    if not found:
        raise ContractError("malformed_document", "number")
    return int(found.group(1), 8)


def _tar(data: bytes, found: _Found) -> None:
    position = 0
    while (header := data[position : position + _BLOCK]).strip(b"\0"):
        if len(header) != _BLOCK or header[257:265] != b"ustar\x0000":
            raise ContractError("malformed_document", "header")
        if _number(header[148:156]) != sum(header) - sum(header[148:156]) + 8 * 32:
            raise ContractError("malformed_document", "checksum")
        kind = header[156:157]
        if kind not in (b"0", b"\0", b"5"):
            raise ContractError("link_or_special")
        if _text(header[157:257]) or header[500:].strip(b"\0"):
            raise ContractError("hidden_data")
        name, prefix, size = _text(header[:100]), _text(header[345:500]), _number(header[124:136])
        start = position + _BLOCK
        found.add(prefix + b"/" + name if prefix else name, start, size, kind == b"5")
        position = start + -(-size // _BLOCK) * _BLOCK
        if data[start + size : position].strip(b"\0"):
            raise ContractError("hidden_data")
    if not position or len(data) - position < 2 * _BLOCK or data[position:].strip(b"\0"):
        raise ContractError("malformed_document", "end of archive")


def _zip(data: bytes, found: _Found) -> None:
    position = 0
    seen: dict[int, tuple[Any, ...]] = {}
    while data[position : position + 4] == b"PK\x03\x04":
        _, _, flags, method, _, _, checksum, packed, size, name_size, extra_size = _LOCAL.unpack_from(data, position)
        if flags & _ENCRYPTED:
            raise ContractError("encrypted")
        # Compressed content, or a size that is written only after the content.
        if method or flags & ~_UTF8:
            raise ContractError("listing_not_verifiable")
        name_at = position + _LOCAL.size
        extra_at = name_at + name_size
        start = extra_at + extra_size
        name = data[name_at:extra_at]
        if packed != size or start + size > len(data):
            raise ContractError("malformed_document", "size")
        if not name.isascii() and not flags & _UTF8:
            raise ContractError("ambiguous_encoding")
        _check_extra(data[extra_at:start])
        found.add(name, start, size, name.endswith(b"/"))
        if zlib.crc32(data[start : start + size]) != checksum:
            raise ContractError("malformed_document", "checksum")
        seen[position] = (flags, method, checksum, packed, size, name)
        position = start + size
    directory, count = position, len(seen)
    while data[position : position + 4] == b"PK\x01\x02":
        found.meter.tick()
        (_, _, _, flags, method, _, _, checksum, packed, size, name_size, extra_size, comment_size, _, _, attributes,
         offset) = _CENTRAL.unpack_from(data, position)
        extra_at = position + _CENTRAL.size + name_size
        name = data[position + _CENTRAL.size : extra_at]
        # Each member is listed once, and both places say the same about it.
        if seen.pop(offset, None) != (flags, method, checksum, packed, size, name):
            raise ContractError("malformed_document", "directory")
        if _KINDS.get((attributes >> 16) & 0o170000, "other") not in (None, name.endswith(b"/")):
            raise ContractError("link_or_special")
        _check_extra(data[extra_at : extra_at + extra_size])
        if comment_size:
            raise ContractError("hidden_data")
        position = extra_at + extra_size
    if seen or data[position:] != _END.pack(b"PK\x05\x06", 0, 0, count, count, position - directory, directory, 0):
        raise ContractError("hidden_data")


def _check_extra(extra: bytes) -> None:
    position = 0
    while position < len(extra):
        kind, size = struct.unpack_from("<2H", extra, position)
        if kind == _UNICODE_PATH:
            raise ContractError("ambiguous_path", "second name")
        position += 4 + size
    if position != len(extra):
        raise ContractError("malformed_document", "extra field")


def read_listing(data: bytes, format: str, limits: dict[str, int], meter: Meter) -> list[dict[str, Any]]:
    """What a listing of this archive has to say, or a refusal."""
    read = {"tar": _tar, "zip": _zip}.get(format)
    if read is None:
        raise ContractError("listing_not_verifiable")
    found = _Found(data, limits, meter)
    try:
        read(data, found)
    except struct.error:  # a header that is cut off
        raise ContractError("malformed_document") from None
    return found.listing()
