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
| Inventory | The chain of catalogues, with every place ever seen and what changed |
| Submission | A claim that some assets are one piece of research |

The same ZIP in two folders is one asset and two occurrences. `submissions` then reports two claims
over the same assets as `same_submission`. Different bytes give only `distinct_content`: who wrote
something needs separate evidence.

## Gaps

`access_denied`, `page_unreadable`, `pagination_lost`, `shortcut_loop`, `shortcut_chain`,
`shortcut_broken`, `walk_limit`, `stale_export`, `export_source_not_seen`, `digest_mismatch`,
`archive_encrypted`, `archive_link`, `archive_limit`, `archive_unreadable`, `ambiguous_path`.

When a scope has a gap, `compare` lists what is no longer seen there as `unknown`, not `removed`.

## Changes between walks

`Inventory(ledger).advance(catalogue, now)` takes in one sealed catalogue and records what changed. Repeating it
changes nothing. An older catalogue is refused (`stale_catalogue`), and so is one that contradicts itself
(`lineage_invalid`, see `check_lineage`).

| Change | Meaning |
|---|---|
| `added`, `removed`, `returned` | A place appeared, disappeared, or came back after it was removed |
| `moved` | The same provider entry is in another folder, and the old folder was fully readable |
| `unknown`, `seen_again` | The place was out of sight because of a gap or a scope that was not walked, and back |
| `inaccessible`, `accessible_again` | Listed, but its content could not be read. The last known asset is kept |
| `revised`, `revised_same_content` | New provider revision, with other or with identical bytes |
| `changed_without_revision` | **Investigate.** Other bytes under the same provider revision |
| `retargeted`, `visibility_changed`, `rerouted` | Shortcut target, sharing, or restricted status changed |

A removed place keeps its row, with its last content and when it was last seen.

## Is it still there?

`holdings(inventory, digests, now)` answers for content that something else relies on, such as a recovered package:

| State | Meaning |
|---|---|
| `present` | The last look found a readable place with these bytes |
| `changed` | The bytes are there, but the provider declares other ones for that file |
| `unreadable` | It is listed, but could not be opened |
| `missing` | Nothing was out of sight, and it is not there |
| `not_checked` | Something was out of sight, or the last look is more than seven days old |

The states are those that the source report of #3 takes as `seen`.

`duplicates(catalogue)` lists content stored more than once: in several files, or in a file and inside an archive. A
shortcut is not a copy. It is private, and does not say which copy is the original.

## Interruption and completeness

`Journal(provider, path, run)` wraps a provider and notes every page. After an interruption, walk again with the
same file: no page is requested twice, and the result equals an uninterrupted walk. File contents are not kept and
are read again. Failed requests are repeated.

`journal.receipt(catalogue)` says for each folder how many pages and items arrived and whether the listing ended:
`listing_ended`, `listing_unfinished`, `provider_incomplete`, `item_repeated` (the folder changed while it was
listed) or the provider's own error. Only `listing_ended` counts
as complete, and only if no folder was left out. It refuses the catalogue of another walk, `catalogue_mismatch`.

## Private and public

- `archive.catalogue` is **private**. It holds provider object ids and member paths. Keep it out of
  Git; `/private/` is ignored.
- `archive.inventory`, `archive.listing` and the journal file are **private** for the same reason. Only
  `change_counts` may be published. `holdings` and `duplicates` are private too.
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
- An item that moved to a folder and was copied back looks like a move. The provider's entry id decides.
- A provider that reuses an entry id, or reports a listing as complete when it is not, is not noticed.
- Nested archives are hashed as members and not opened.
- Object identity across owners belongs to `source_identity` (#8). Register an asset there before
  anything relies on it.

### Authorize provider calls and archive inspection

A future authorized provider can supply `authorize=...` to `walk`. The walk asks
it before metadata resolution, every listing page, byte reads, and archive
inspection. The request names the scope, provider, object and revision where
known. The walk checks again after metadata, listing and byte reads. The connector
must enforce live scope and rights at the provider boundary. A cached page or shortcut target does not supply
permission. Existing callback-free examples are synthetic fixtures.

A checksum mismatch prevents member inspection. A corrupt archive quarantines
every observed copy whose inspection failed, while retaining one content
identity for its observed bytes. If two native revisions both appear, the export
is pending and the ambiguity remains visible. The public summary groups provider
errors under bounded codes and keeps object details in the private catalogue.

Drive documents, spreadsheets and reports can be listed as native revisions.
A revision-pinned export records its native object, native revision and rendition
MIME separately. A versioned manifest with stable bytes can be listed as a
file and checked against its declared digest. A rendition is pending when its
source revision is missing, stale or ambiguous in the same scope. An observed
revision in a different scope cannot settle it.

## Recorded Drive boundary

`archive.rehearse_drive` projects synthetic Drive v3 folder, file, native
document, spreadsheet and shortcut responses into the existing walker. The
recorded read is keyed by object and exact version. The walker checks the
supplied operation-specific authorization before and after provider reads,
keeps denied data out of the result, and reports incomplete pagination.
Repeating a sealed observation leaves the inventory unchanged. A later
provider version produces a new occurrence. The aggregate summary omits
identifiers. The rehearsal accepts only synthetic fixture identifiers.

A live provider requires an owner-confirmed inventory of roots and an
approved read-only credential held outside Git. Approve metadata, listing,
version-pinned binary reads and native exports separately by principal,
purpose and expiry. The reviewed transport must pin each requested object's
version to the returned bytes and bind native exports to the exact source
version. It must bound page and response sizes and return a gap on partial
listing, permission change, failed integrity check or missing version.
Keep the provider journal and unredacted catalogue in private approved
storage. Only aggregate counts go to public review. The register still
requires its own signed identity and access scope. This interface grants
no access, ingestion, training or register-write authority.
