"""A synthetic in-memory provider with controllable failures."""

import io
import zipfile

from archive import Item, Page
from fzkml_common import ContractError


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(zipfile.ZipInfo(name, (2030, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


class Memory:
    name = "memory"

    def __init__(self, folders: dict[str, list[Item]], contents: dict[str, bytes], size: int = 2):
        self.folders, self.contents, self.size = folders, contents, size
        self.denied: set[str] = set()
        self.lost: set[str] = set()  # folders whose second page never arrives
        self.reads: list[str] = []

    def page(self, container, token):
        if container in self.denied or container not in self.folders:
            raise ContractError("access_denied")
        if token and container in self.lost:
            raise ContractError("token_expired")
        start = int(token or 0)
        rows = self.folders[container]
        following = str(start + self.size) if start + self.size < len(rows) else None
        return Page(tuple(rows[start : start + self.size]), following)

    def item(self, object):
        if object in self.folders:
            return Item(object, object, "folder")
        for rows in self.folders.values():
            for row in rows:
                if row.object == object:
                    return row
        raise ContractError("not_found")

    def read(self, object, revision):
        self.reads.append(object)
        if object in self.denied:
            raise ContractError("access_denied")
        return self.contents[object]


PACK = zipped({"a/notes.txt": b"notes", "b/table.csv": b"id\n1\n", "evaluator-only.csv": b"no"})


def example() -> Memory:
    return Memory(
        {
            "root-core": [
                Item("pack-1", "pack.zip", "file", media_type="application/zip"),
                Item("doc-1", "Plan", "native", revision="7", media_type="application/x-doc"),
                Item("pdf-1", "Plan.pdf", "file", export_of=("doc-1", "6")),
                Item("sub", "Sub", "folder"),
            ],
            "sub": [
                Item("pack-2", "copy of pack.zip", "file", media_type="application/zip"),
                Item("loop", "up", "shortcut", target="root-core"),
                Item("secret", "Answer Key.csv", "file"),
            ],
            "root-os": [
                Item("link", "pack", "shortcut", target="pack-1"),
                Item("notes", "notes.txt", "file"),
            ],
        },
        {"pack-1": PACK, "pack-2": PACK, "pdf-1": b"pdf", "notes": b"notes", "secret": b"answers"},
    )


SCOPES = {"core": "root-core", "os": "root-os"}
