"""List archives in memory. Nothing is ever extracted to a file system."""

import io
import stat
import struct
import tarfile
import zipfile
import zlib
from collections.abc import Iterator
from typing import Any

from fzkml_common import ContractError, sha256
from source_identity.paths import check_members

from .limits import Meter

_CHUNK = 65536
_ARCHIVE_START = (
    b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c",
    b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd", b"\x04\x22\x4d\x18", b"!<arch>\n", b"MSCF", b"xar!",
)
_ARCHIVE_NAME = (
    ".7z", ".a", ".ar", ".br", ".bz2", ".cab", ".cpio", ".deb", ".docx", ".dmg", ".ear", ".egg", ".epub",
    ".gz", ".iso", ".jar", ".lz", ".lz4", ".lzma", ".odt", ".pptx", ".rar", ".rpm", ".tar", ".tbz", ".tgz",
    ".txz", ".war", ".whl", ".xlsx", ".xz", ".zip", ".zst",
)
_FORMATS = {".txt": "text", ".md": "markdown", ".json": "json"}

_LOCAL = struct.Struct("<4s5H3L2H")
_END = struct.Struct("<4s4H2LH")
_NUMBERS = struct.Struct("<3L")
_DIRECTORY_ENTRY, _LENGTHS_AT, _LENGTHS = 46, 28, struct.Struct("<3H")
_USTAR = b"ustar\x0000"
_ENCRYPTED = 0x1 | 0x40 | 0x2000
_DESCRIPTOR = 0x8
_UTF8 = 0x800
_UNICODE_PATH = 0x7075

Parts = dict[str, list[dict[str, Any]]]


def _inflate(raw: bytes, item: zipfile.ZipInfo, meter: Meter) -> bytes:
    """Unpack one zip member. Its sizes and checksum are promises, and nothing may be left over."""
    if item.compress_type == zipfile.ZIP_STORED:
        content = raw
    else:
        unpacker = zlib.decompressobj(-15)
        parts, total, waiting = [], 0, raw
        while not unpacker.eof:
            meter.tick()
            part = unpacker.decompress(waiting, _CHUNK)
            waiting = unpacker.unconsumed_tail
            total += len(part)
            if total > item.file_size or not (part or waiting or unpacker.eof):
                raise ContractError("malformed_document", "size")
            parts.append(part)
        if unpacker.unused_data or waiting:
            raise ContractError("hidden_data")
        content = b"".join(parts)
    if len(content) != item.file_size or zlib.crc32(content) != item.CRC:
        raise ContractError("malformed_document", "size")
    return content


def describe(path: str, content: bytes, offset: int) -> dict[str, Any]:
    """One line of a listing. ``offset`` is where the member's bytes begin in the archive, packed or not."""
    lower = path.lower()
    if lower.endswith(_ARCHIVE_NAME) or content.startswith(_ARCHIVE_START) or (
        # A zip is found from its end, so anything may stand before it.
        content[257:262] == b"ustar" or b"PK\x05\x06" in content
    ):
        raise ContractError("nested_archive")
    suffix = lower[lower.rfind("."):] if "." in lower.rsplit("/", 1)[-1] else ""
    return {
        "path": path, "digest": sha256(content), "size": len(content), "offset": offset,
        "format": _FORMATS.get(suffix, "other"),
    }


def _check_names(files: list[str], directories: list[str]) -> None:
    names = files + directories
    if len(set(names)) != len(names):
        raise ContractError("duplicate_path")
    # A marker inside each directory exposes a file that uses the same name.
    check_members([*files, *(f"{name}/-directory-marker-" for name in directories)])


def _parts(contents: Iterator[tuple[str, bytes, int]]) -> Parts:
    found = [describe(*item) for item in contents]
    return {"segments": [], "members": sorted(found, key=lambda item: item["path"])}


def _extra_fields(extra: bytes) -> set[int]:
    found, position = set(), 0
    while position < len(extra):
        if position + 4 > len(extra):
            raise ContractError("malformed_document", "extra field")
        kind, length = struct.unpack_from("<HH", extra, position)
        found.add(kind)
        position += 4 + length
    if position != len(extra):
        raise ContractError("malformed_document", "extra field")
    return found


def _check_layout(
    data: bytes, items: list[zipfile.ZipInfo], start_of_directory: int
) -> list[tuple[zipfile.ZipInfo, bytes, int]]:
    """Return the packed bytes of each member and where they begin. Every byte belongs to one member or to the directory."""
    end = len(data) - _END.size
    if _END.unpack_from(data, end) != (
        b"PK\x05\x06", 0, 0, len(items), len(items), end - start_of_directory, start_of_directory, 0
    ) or any(item.comment for item in items):
        raise ContractError("hidden_data")
    # The library ignores an entry that claims more bytes than the directory has left.
    position = start_of_directory
    for _ in items:
        position += _DIRECTORY_ENTRY + sum(_LENGTHS.unpack_from(data, position + _LENGTHS_AT))
    if position != end:
        raise ContractError("malformed_document", "directory")
    position = 0
    packed = []
    for item in sorted(items, key=lambda entry: entry.header_offset):
        if item.header_offset != position:
            raise ContractError("hidden_data")
        header = _LOCAL.unpack_from(data, position)
        if header[0] != b"PK\x03\x04" or (header[2], header[3]) != (item.flag_bits, item.compress_type):
            raise ContractError("malformed_document", "local header")
        name_end = position + _LOCAL.size + header[9]
        end_of_extra = name_end + header[10]
        if data[position + _LOCAL.size : name_end] != item.orig_filename.encode():
            raise ContractError("malformed_document", "local header")
        if _UNICODE_PATH in _extra_fields(item.extra) | _extra_fields(data[name_end:end_of_extra]):
            raise ContractError("ambiguous_path", "second name")
        position = end_of_extra + item.compress_size
        packed.append((item, data[end_of_extra:position], end_of_extra))
        numbers = (header[6], header[7], header[8])
        if item.flag_bits & _DESCRIPTOR:
            position += 4 if data[position : position + 4] == b"PK\x07\x08" else 0
            numbers = _NUMBERS.unpack_from(data, position)
            position += _NUMBERS.size
        if numbers != (item.CRC, item.compress_size, item.file_size):
            raise ContractError("malformed_document", "local header")
    if position != start_of_directory:
        raise ContractError("hidden_data")
    return packed


def list_zip(data: bytes, limits: dict[str, int], meter: Meter) -> Parts:
    if not data.startswith(b"PK\x03\x04"):
        raise ContractError("malformed_document")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            items = archive.infolist()
            if archive.comment:
                raise ContractError("hidden_data")
            if len(items) > limits["members"]:
                raise ContractError("too_many_members")
            files, directories = [], []
            for item in items:
                meter.tick()
                if item.flag_bits & _ENCRYPTED:
                    raise ContractError("encrypted")
                if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ContractError("unsupported_format")
                if not item.orig_filename.isascii() and not item.flag_bits & _UTF8:
                    raise ContractError("ambiguous_encoding")
                name = item.orig_filename
                kind = stat.S_IFMT(item.external_attr >> 16)
                if kind not in (0, stat.S_IFDIR if name.endswith("/") else stat.S_IFREG):
                    raise ContractError("link_or_special")
                if name.endswith("/"):
                    if item.file_size:
                        raise ContractError("malformed_document", "directory with content")
                    directories.append(name[:-1])
                else:
                    files.append(name)
                if item.file_size > limits["compression_ratio"] * max(item.compress_size, 1):
                    raise ContractError("expansion_exceeded")
            if sum(item.file_size for item in items) > limits["expanded_bytes"]:
                raise ContractError("expansion_exceeded")
            _check_names(files, directories)
            packed = _check_layout(data, items, archive.start_dir)

            def contents() -> Iterator[tuple[str, bytes, int]]:
                for item, raw, offset in packed:
                    content = _inflate(raw, item, meter)
                    if not item.orig_filename.endswith("/"):
                        yield item.orig_filename, content, offset

            return _parts(contents())
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError,
            struct.error, UnicodeDecodeError, ValueError) as error:
        if isinstance(error, ContractError):
            raise
        raise ContractError("malformed_document") from None


def list_tar(data: bytes, limits: dict[str, int], meter: Meter) -> Parts:
    """Uncompressed tar only. Extended headers are refused, because they rename members."""
    try:
        with tarfile.open(
            fileobj=io.BytesIO(data), mode="r:", encoding="utf-8", errors="strict"
        ) as archive:
            items: list[tarfile.TarInfo] = []
            end = expanded = 0
            while (item := archive.next()) is not None:
                meter.tick()
                if item.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
                    raise ContractError("link_or_special")
                own_header = item.offset == end and item.offset_data == end + tarfile.BLOCKSIZE
                if item.pax_headers or archive.pax_headers or not own_header:
                    raise ContractError("unsupported_format", "extended header")
                # Without this exact mark, tools disagree on whether the name has a second part.
                if data[item.offset + 257 : item.offset + 265] != _USTAR:
                    raise ContractError("unsupported_format", "not ustar")
                if item.isdir() and item.size:
                    raise ContractError("malformed_document", "directory with content")
                items.append(item)
                expanded += item.size
                end = item.offset_data + -(-item.size // tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE
                if data[item.offset_data + item.size : end].strip(b"\0"):
                    raise ContractError("hidden_data")
                if len(items) > limits["members"]:
                    raise ContractError("too_many_members")
                if expanded > limits["expanded_bytes"]:
                    raise ContractError("expansion_exceeded")
            # The library stops quietly at a damaged header. Only zeros may follow the last member.
            tail = data[end:]
            if not items or len(tail) < 2 * tarfile.BLOCKSIZE or tail.strip(b"\0"):
                raise ContractError("malformed_document", "end of archive")
            _check_names(
                [item.name for item in items if item.isreg()], [item.name for item in items if item.isdir()]
            )

            def contents() -> Iterator[tuple[str, bytes, int]]:
                for item in items:
                    meter.tick()
                    content = data[item.offset_data : item.offset_data + item.size]
                    if len(content) != item.size:
                        raise ContractError("malformed_document", "size")
                    if item.isreg():
                        yield item.name, content, item.offset_data

            return _parts(contents())
    except UnicodeDecodeError:
        raise ContractError("ambiguous_encoding") from None
    except (tarfile.TarError, EOFError, struct.error, ValueError) as error:
        if isinstance(error, ContractError):
            raise
        raise ContractError("malformed_document") from None
