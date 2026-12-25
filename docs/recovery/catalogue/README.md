# Archive catalogue

**Status:** the format and rules are ready and tested on synthetic data. The real folder has not
been catalogued, because no session could read it. The earlier audit's totals are therefore not
confirmed here.

## Model

| Term | Meaning |
|---|---|
| Asset, `bytes:…` | Content, identified by the SHA-256 this code computed |
| Asset, `native:…` | One provider revision of a document that has no stable bytes |
| Occurrence | A place where an asset was seen: scope, folder, object, revision |
| Export | A `bytes` asset linked to the native revision it came from |
| Gap | Something the walk could not see, with a code |
| Submission | A claim that some assets are one piece of research |

The same ZIP in two folders is one asset and two occurrences. `submissions` then reports two claims
over the same assets as `same_submission`. Different bytes give only `distinct_content`: who wrote
something needs separate evidence.

## Gaps

`access_denied`, `page_unreadable`, `pagination_lost`, `shortcut_loop`, `shortcut_chain`,
`shortcut_broken`, `walk_limit`, `stale_export`, `export_source_not_seen`, `digest_mismatch`,
`archive_encrypted`, `archive_link`, `archive_limit`, `archive_unreadable`, `ambiguous_path`.

When a scope has a gap, `compare` lists what is no longer seen there as `unknown`, not `removed`.

## Private and public

- `archive.catalogue` is **private**. It holds provider object ids and member paths. Keep it out of
  Git; `/private/` is ignored.
- `archive.summary` is public. It has counts and gap codes, and no field for anything else.
- Items with evaluator-only names are listed as `restricted`. Their content is never requested.
- A folder with such a name is not even listed. It appears as the gap `restricted_folder`, so the
  catalogue is not complete. A folder of connection tests routes everything below it as `transport`.
- Screening goes by name. An answer file with an innocent name, or a shortcut to a file whose own folder
  is restricted, is not recognised. Give the walker an account that cannot open evaluator folders.
- `permitted` is empty unless a rights decision (#9) fills it. Being readable or public grants
  nothing.

## Connect a provider

Implement three read-only methods, `page`, `item` and `read`, and raise `ContractError` when
something is unreadable. For Google Drive, `page` maps to a file listing with `parents`, and must set
`complete=False` when the API reports an incomplete search. Then:

```python
catalogue = walk(provider, {"core": CORE_ID, "os": OS_ID}, observed_at=now)
```

## Limits

- A digest or CRC match shows equal bytes. It does not show authorship, rights or truth.
- Archives are read in process, with bounds on size and members. Archives from outside belong in the
  isolated worker of #12.
- Nested archives are hashed as members and not opened.
- Object identity across owners belongs to `source_identity` (#8). Register an asset there before
  anything relies on it.
