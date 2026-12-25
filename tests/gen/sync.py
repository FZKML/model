"""Sync record fixtures."""

from remote_support import RemoteWorld
from support import NOW, copy, encode, reseal


def build() -> dict[str, bytes]:
    world = RemoteWorld()
    # A fixed name, because a real store picks a random one.
    world.store.db.execute("DROP TRIGGER facts_no_update")
    world.store.db.execute("UPDATE facts SET value = ? WHERE fact = 'instance'", ("0" * 32,))
    one, two, three = world.copied("one", "two", "three")
    tombstone = world.sync.forget(one, "revoked", NOW)
    checkpoint = world.sync.checkpoint(NOW)
    complete = world.sync.restore(checkpoint, NOW).report
    del world.cloud.bucket.objects[world.name(two)]
    partial = world.sync.restore(checkpoint, NOW).report
    world.sync.checkpoint(NOW)
    refused = world.sync.restore(checkpoint, NOW).report
    world.close()

    def broken(record: object, **changes: object) -> bytes:
        changed = copy(record)
        changed["payload"].update(changes)
        return encode(reseal(changed))

    (part,) = checkpoint.parts
    return {
        "valid/checkpoint.json": encode(checkpoint.record),
        "valid/part.json": encode(part),
        "valid/tombstone.json": encode(tombstone),
        "valid/recovery-complete.json": encode(complete),
        "valid/recovery-partial.json": encode(partial),
        "valid/recovery-refused.json": encode(refused),
        "invalid/unknown_field--key-in-part.json": broken(part, key="synthetic"),
        "invalid/unknown_field--location-in-checkpoint.json": broken(checkpoint.record, bucket="synthetic"),
        "invalid/schema_violation--reason-unknown.json": broken(tombstone, reason="tidy"),
        "invalid/schema_violation--digest-as-name.json": broken(
            part, objects=[{**part["payload"]["objects"][0], "name": three}]
        ),
    }
