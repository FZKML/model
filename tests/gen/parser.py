"""Parser record fixtures."""

from parsing_support import MARKDOWN, ParsingWorld, zipped
from support import copy, encode, reseal
from trust_support import T1


def build() -> dict[str, bytes]:
    world = ParsingWorld()
    request = world.request(world.document(MARKDOWN), "markdown")
    text, archive, unsafe = world.parse(MARKDOWN, "markdown"), world.parse(zipped(), "zip"), world.parse(b"\xff")
    source = world.document(b"Parsed by a mock worker.\n")
    asked = world.request(source)
    placed = world.parsing.parse(
        asked, b"Parsed by a mock worker.\n", crossing=world.permit(asked), rights=world.rights(source), now=T1,
        worker=world.place(asked),
    )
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
        "valid/run-accepted-from-worker.json": encode(placed.run),
        "invalid/unknown_field--worker-run-in-old-version.json": broken(placed.run, schema_version="1.0.0"),
        "invalid/schema_violation--worker-without-boundary.json": broken(
            placed.run, worker={name: value for name, value in placed.run["payload"]["worker"].items() if name != "boundary"}),
        "valid/run-quarantined.json": encode(unsafe.run),
        "invalid/schema_violation--trusted-document.json": broken(text.document, trusted=True),
        "invalid/schema_violation--unsupported-format.json": broken(request, format="pdf"),
        "invalid/unknown_field--open-network.json": broken(request, network="any"),
    }
