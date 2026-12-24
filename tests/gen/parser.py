"""Parser record fixtures."""

from parsing_support import MARKDOWN, ParsingWorld, zipped
from support import copy, encode, reseal


def build() -> dict[str, bytes]:
    world = ParsingWorld()
    request = world.request(world.document(MARKDOWN), "markdown")
    text, archive, unsafe = world.parse(MARKDOWN, "markdown"), world.parse(zipped(), "zip"), world.parse(b"\xff")
    world.close()

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    return {
        "valid/request.json": encode(request),
        "valid/document-markdown.json": encode(text.document),
        "valid/document-zip-listing.json": encode(archive.document),
        "valid/run-accepted.json": encode(text.run),
        "valid/run-quarantined.json": encode(unsafe.run),
        "invalid/schema_violation--trusted-document.json": broken(text.document, trusted=True),
        "invalid/schema_violation--unsupported-format.json": broken(request, format="pdf"),
        "invalid/unknown_field--open-network.json": broken(request, network="any"),
    }
