# Bounded parsing (#12)

Answers: **what text, on which lines, does exactly this source contain?** or **why was it
quarantined?** There is nothing in between: a problem anywhere quarantines the whole source, and a
quarantined source returns no document, so no index can store part of it.

**Synthetic sources only.** Parsing here runs in the calling process, which contains nothing. A source
from any other ecosystem is refused with `isolation_required` until a worker (#21) with an accepted
containment boundary exists.

## Through the worker

`Parsing.parse(…, worker=Placement(runner, image, decision))` sends the request to the runner of #21.
The runner accepts only a mock, and sources that are not synthetic are refused before dispatch.

| Ending of the worker run | What happens to the source |
|---|---|
| Succeeded, and the document matches the source | Accepted. The receipt names the worker run and its boundary |
| Succeeded, but the document is wrong | Quarantined, and not tried again |
| Limit exceeded, bad exit code, unexpected or missing output, changed input | Quarantined, and not tried again |
| Cancelled, timed out, refused at start, interrupted, backend or teardown failed | No document. May be tried again, because it says nothing about the source |
| Refused before the run began | Nothing recorded. The error is raised |

The caller compares the result with the source before issuing a document. It checks JSON grammar,
duplicate keys, byte length, and nesting on the exact source bytes even if a worker reports success.
The caller's verification uses one separate `seconds` budget for the entire check. An expired
verification returns no document and records `time_exceeded`, which allows a fresh attempt.
JSON validation materializes at most one segment of data. Archive verification compares stored
member spans without unpacking them.

## Checking a listing

A listing says for each member where its bytes begin in the archive (`offset`). `read_listing` in
[`listing.py`](listing.py) walks the archive a second time, with its own code and without unpacking, and takes the
digest of the bytes at each place. The listing must be exactly the same. So a parser or worker that drops, invents,
renames or moves a member is found out, and so is one that does not report an unsafe archive.

This works only if the members are in the archive as they are:

| Archive | Can it be checked? |
|---|---|
| Plain `ustar` | Yes |
| Zip whose members are all stored without compression | Yes |
| Zip with a compressed member, or with sizes only after the content | **No.** `listing_not_verifiable`, in a worker and in this process |
| Compressed tar, 7z, RAR and everything else | Not supported at all |

To check a compressed member, the calling process would have to unpack hostile input, which is what the worker is for.
Asking two workers does not help while both use the same code. **Most zip files in real life are compressed, so
they are refused.** Convert them outside, and register the result as a source of its own.

## Formats

| Format | Parser | Result |
|---|---|---|
| `text` | `text` 1.0.0 | Paragraphs |
| `markdown` | `markdown` 1.0.0 | Headings, paragraphs, fenced code |
| `json` | `json` 1.0.0 | The text, after checking it is one unambiguous value |
| `zip` | `zip_listing` 2.0.0 | Members with path, digest, size and place |
| `tar` | `tar_listing` 2.0.0 | The same, uncompressed tar only |

A request names parser and version exactly. The receipt adds a digest of the parser's code. PDF, office
files, HTML and compressed tar are not supported: they need larger parsers, and those need the worker.

Archives are listed, never extracted. To parse a member, register it as its own source (#8) and make a
request for it, with its own rights.

## Order of checks

1. The request is well formed, the parser is pinned, and limits are within the ceilings.
2. The bytes match a known, unconflicted source identity.
3. The source is synthetic, and the same bytes were not quarantined before, under any name, format or limit.
   Only a changed parser gets another try.
4. The rights engine (#9) allows `indexing` now.
5. The gate (#5) accepts a `parse` capability for this exact request, once.
6. The parser runs. `check_document` then compares its output with the source, without trusting it:
   every segment must equal the lines it names, with the right kind, and no line with text may be missing.
   An archive listing must equal a second reading of the archive.
7. Rights are checked again, and the receipt is written.

## Limits

| Limit | Ceiling | Meaning |
|---|---|---|
| `input_bytes` | 8,388,608 | Source size |
| `expanded_bytes` | 67,108,864 | All members together, unpacked |
| `compression_ratio` | 100 | Per zip member |
| `members` | 2,000 | Files and directories |
| `segments` | 5,000 | Parts of a text |
| `segment_bytes` | 65,536 | One part |
| `seconds` | 10 | Time limit for parsing and, separately, for caller-side verification |
| JSON nesting | 128 | Container levels, ignoring delimiters inside strings |

A document must also fit in one record of 1 MiB. Memory, processes and disk are limited by the
`document_parsing` profile of #21. In the calling process they are not limited.

## Quarantine reasons

| Code | Cause |
|---|---|
| `ambiguous_encoding` | Not UTF-8, a byte order mark, or a control character |
| `malformed_document` | Damaged, truncated, duplicate keys, sizes that do not match |
| `ambiguous_path`, `duplicate_path` | A name that is not normal, or that two systems could confuse |
| `link_or_special` | Symbolic link, hard link, device or pipe |
| `nested_archive` | An archive in the archive, by name or by content |
| `hidden_data` | Bytes that no member accounts for: before, between, inside or after members, or in a comment |
| `encrypted`, `unsupported_format` | Cannot be read, or uses a feature that is refused |
| `too_deep` | JSON container nesting exceeds its limit |
| `expansion_exceeded`, `too_many_members`, `output_too_large` | Over a limit |
| `time_exceeded` | Too slow. The only reason that may be tried again |
| `listing_not_verifiable` | An archive whose listing nobody could compare with the source |
| `listing_evidence_missing` | A listing of the older form, which does not say where the members are |
| `unexpected_output`, `output_incomplete`, `not_reproducible` | The parser's output is wrong |
| `parser_failed` | Any other failure |

## Limits of this module

- Zip extra fields, times, permissions and owner names are allowed and not reported, because common tools write
  them. They can carry data.
- Both readings share the rules for names and for nested archives. A mistake there is not found by comparing.
- Tar must be plain `ustar`. Older and GNU headers are refused.
- Python's own `zipfile`, `tarfile`, `zlib` and `json` read the input. A flaw there is not contained.
- Time is checked between steps. A single standard-library call is not interrupted. The JSON call receives at
  most one segment (64 KiB), with depth checked first.
- Hidden characters are kept and counted. Whoever shows or uses the text must handle them.
- Parsed text is data. An instruction in it has no effect here, and must have none later.
- A withdrawal after the receipt is written does not delete the document. That is #18.
