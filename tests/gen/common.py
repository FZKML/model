"""Envelope conformance fixtures."""

from support import copy, digest, encode, note, reseal


def _changed(path: str, value: object, *, fix_digests: bool = True) -> bytes:
    record = copy(note())
    *parents, last = path.split("/")
    node = record
    for part in parents:
        node = node[part]
    node[last] = value
    return encode(reseal(record) if fix_digests else record)


def build() -> dict[str, bytes]:
    first = note()
    decided = note(
        "\u00e9 \U0001f600 \" \\ \n \u001f",
        subject_id="synthetic:note:2",
        inputs=[
            {"role": "source", "id": "synthetic:b", "revision": "2", "digest": digest("b")},
            {"role": "source", "id": "synthetic:a", "revision": "1", "digest": digest("a")},
        ],
        outcome="NO_DECISION",
        reasons=["missing_review", "contradictory_evidence"],
    )
    plain = encode(first)
    unsorted = copy(decided)
    unsorted["envelope"]["inputs"].reverse()
    orphan = copy(first)
    orphan["envelope"]["revision"] = 2
    bad = "invalid/"
    return {
        "valid/minimal.json": plain,
        "valid/decision-with-inputs.json": encode(decided),
        "valid/second-revision.json": encode(note("changed", previous=first)),
        bad + "duplicate_key--purpose.json": plain.replace(
            b'"purpose":', b'"purpose": "training",\n    "purpose":'
        ),
        bad + "duplicate_key--escaped.json": plain.replace(
            b'"purpose":', b'"purp\\u006fse": "training",\n    "purpose":'
        ),
        bad + "unknown_field--envelope.json": _changed("envelope/authorized", True),
        bad + "unknown_field--payload.json": _changed("payload/authorized", True),
        bad + "unknown_field--record.json": encode({**first, "authorized": True}),
        bad + "unsupported_major--envelope.json": _changed("envelope/schema_version", "2.0.0"),
        bad + "unsupported_version--envelope.json": _changed("envelope/schema_version", "1.9.0"),
        bad + "unsupported_major--payload.json": _changed("payload/schema_version", "2.0.0"),
        bad + "unknown_kind--unregistered.json": _changed("envelope/kind", "common.missing"),
        bad + "unknown_kind--building-block.json": _changed("envelope/kind", "common.envelope"),
        bad + "malformed_timestamp--naive.json": _changed("envelope/created_at", "2030-01-02T03:04:05"),
        bad + "malformed_timestamp--offset.json": _changed("envelope/created_at", "2030-01-02T03:04:05+00:00"),
        bad + "malformed_timestamp--impossible.json": _changed("envelope/created_at", "2030-02-30T00:00:00Z"),
        bad + "digest_mismatch--envelope.json": _changed("envelope/purpose", "training", fix_digests=False),
        bad + "digest_mismatch--payload.json": _changed("payload/text", "swapped", fix_digests=False),
        bad + "unsupported_number--float.json": plain.replace(b'"revision": 1', b'"revision": 1.0'),
        bad + "unsupported_number--nan.json": plain.replace(b'"policy_epoch": 0', b'"policy_epoch": NaN'),
        bad + "unsupported_number--beyond-interoperable-range.json": plain.replace(
            b'"policy_epoch": 0', b'"policy_epoch": 9007199254740992'
        ),
        bad + "lone_surrogate--text.json": plain.replace(b'"hello"', b'"\\ud800"'),
        bad + "not_utf8--latin-1.json": plain.replace(b'"hello"', b'"\xe9"'),
        bad + "malformed_json--byte-order-mark.json": b"\xef\xbb\xbf" + plain,
        bad + "malformed_json--truncated.json": plain[:-4],
        bad + "schema_violation--missing-actor.json": plain.replace(b'"actor"', b'"purpose_actor"').replace(
            b'"purpose_actor": {\n      "id": "test:producer",\n      "role": "producer"\n    },\n    ', b""
        ),
        bad + "schema_violation--trailing-newline-in-kind.json": _changed("envelope/kind", "common.note\n"),
        bad + "unsorted_set--inputs.json": encode(reseal(unsorted)),
        bad + "broken_lineage--revision-without-predecessor.json": encode(reseal(orphan)),
    }
