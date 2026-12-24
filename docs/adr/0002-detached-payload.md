# 0002 · Eleven envelope fields, detached payload

**Status** Proposed (#2). Needs owner acceptance.

## Context

#2 fixes eleven envelope fields. Every module also needs its own data. Adding a twelfth field, or
letting modules add fields, would break the rule that unknown fields fail closed.

## Decision

The envelope carries exactly the eleven fields. Module data sits beside it in a payload with its own
schema and version, bound by `subject.digest`. The two travel together as a record.

The payload's schema is found by name: kind `source.identity` with payload version `1.0.0` is
`schemas/source/identity-1.0.0.json`. Adding a kind means adding a file.

`digest` covers the canonical envelope without `digest`. It covers the payload through
`subject.digest`, so one value identifies the whole record without referring to itself.

## Consequences

A payload can change version without touching the envelope. A reader can check lineage and epoch
without understanding the payload. The envelope alone does not prove the payload is valid, so
readers must verify the whole record.
