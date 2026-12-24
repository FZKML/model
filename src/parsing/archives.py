"""List archives in memory. Nothing is ever extracted to a file system."""

import io
import stat
import struct
import tarfile
import zipfile
import zlib
from collections.abc import Iterator
from typing import IO, Any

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
_ENCRYPTED = 0x1 | 0x40 | 0x2000
_DESCRIPTOR = 0x8
_UTF8 = 0x800
_UNICODE_PATH = 0x7075

Parts = dict[str, list[dict[str, Any]]]


def _read(stream: IO[bytes], size: int, meter: Meter) -> bytes:
    """Read exactly ``size`` bytes. The declared size is a promise the archive must keep."""
    parts, total = [], 0
    while True:
        meter.tick()
        part = stream.read(min(_CHUNK, size + 1 - total))
        if not part:
            break
        parts.append(part)
        total += len(part)
        if total > size:
            raise ContractError("malformed_document", "size")
    if total != size:
        raise ContractError("malformed_document", "size")
    return b"".join(parts)


def _member(path: str, content: bytes) -> dict[str, Any]:
    lower = path.lower()
    if lower.endswith(_ARCHIVE_NAME) or content.startswith(_ARCHIVE_START) or content[257:262] == b"ustar":
        raise ContractError("nested_archive")
    suffix = lower[lower.rfind("."):] if "." in lower.rsplit("/", 1)[-1] else ""
    return {
        "path": path, "digest": sha256(content), "size": len(content),
        "format": _FORMATS.get(suffix, "other"),
    }


def _check_names(files: list[str], directories: list[str]) -> None:
    names = files + directories
    if len(set(names)) != len(names):
        raise ContractError("duplicate_path")
    # A marker inside each directory exposes a file that uses the same name.
    check_members([*files, *(f"{name}/-directory-marker-" for name in directories)])


def _parts(contents: Iterator[tuple[str, bytes]]) -> Parts:
    found = [_member(path, content) for path, content in contents]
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


def _check_layout(data: bytes, items: list[zipfile.ZipInfo], start_of_directory: int) -> None:
    """Every byte before the central directory belongs to exactly one listed member."""
    position = 0
    for item in sorted(items, key=lambda entry: entry.header_offset):
        if item.header_offset != position:
            raise ContractError("hidden_data")
        header = _LOCAL.unpack_from(data, position)
        if header[0] != b"PK\x03\x04" or (header[2], header[3]) != (item.flag_bits, item.compress_type):
            raise ContractError("malformed_document", "local header")
        name_end = position + _LOCAL.size + header[9]
        end_of_extra = name_end + header[10]
        if _UNICODE_PATH in _extra_fields(item.extra) | _extra_fields(data[name_end:end_of_extra]):
            raise ContractError("ambiguous_path", "second name")
        position = end_of_extra + item.compress_size
        if item.flag_bits & _DESCRIPTOR:
            position += 4 if data[position : position + 4] == b"PK\x07\x08" else 0
            position += 12
        elif (header[7], header[8]) != (item.compress_size, item.file_size):
            raise ContractError("malformed_document", "local header")
    if position != start_of_directory:
        raise ContractError("hidden_data")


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
            _check_layout(data, items, archive.start_dir)

            def contents() -> Iterator[tuple[str, bytes]]:
                for item in items:
                    if not item.orig_filename.endswith("/"):
                        with archive.open(item) as stream:
                            yield item.orig_filename, _read(stream, item.file_size, meter)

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
                if item.isdir() and item.size:
                    raise ContractError("malformed_document", "directory with content")
                items.append(item)
                expanded += item.size
                end = item.offset_data + -(-item.size // tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE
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

            def contents() -> Iterator[tuple[str, bytes]]:
                for item in items:
                    if item.isreg():
                        yield item.name, _read(io.BytesIO(
                            data[item.offset_data : item.offset_data + item.size]), item.size, meter)

            return _parts(contents())
    except UnicodeDecodeError:
        raise ContractError("ambiguous_encoding") from None
    except (tarfile.TarError, EOFError, struct.error, ValueError) as error:
        if isinstance(error, ContractError):
            raise
        raise ContractError("malformed_document") from None
