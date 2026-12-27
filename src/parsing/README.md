# Bounded parsing (#12)

Answers: **what text, on which lines, does exactly this source contain?** or **why was it
quarantined?** There is nothing in between: a problem anywhere quarantines the whole source, and a
quarantined source returns no document, so no index can store part of it.

**Synthetic sources only.** Parsing here runs in the calling process, which contains nothing. A source
from any other ecosystem is refused with `isolation_required` until a worker (#21) with an accepted
containment boundary exists.

## Through the worker

`Parsing.parse(…, worker=Placement(runner, image, decision))` sends the same request to the runner of #21. No
parser runs in the calling process then. **This does not open anything:** the runner accepts only a mock, and
sources that are not synthetic are refused before that.

| Ending of the worker run | What happens to the source |
|---|---|
| Succeeded, and the document matches the source | Accepted. The receipt names the worker run and its boundary |
| Succeeded, but the document is wrong | Quarantined, and not tried again |
| Limit exceeded, bad exit code, unexpected or missing output, changed input | Quarantined, and not tried again |
| Cancelled, timed out, refused at start, interrupted, backend or teardown failed | No document. May be tried again, because it says nothing about the source |
| Refused before the run began | Nothing recorded. The error is raised |

The calling process still compares the result with the source. For that it reads the bytes as text, line by
line. It never opens an archive or reads JSON from the source, so two things rest on the worker alone:
whether a JSON text is one unambiguous value, and what is in an archive. That is why archives are refused here.

## Formats

| Format | Parser | Result |
|---|---|---|
| `text` | `text` 1.0.0 | Paragraphs |
| `markdown` | `markdown` 1.0.0 | Headings, paragraphs, fenced code |
| `json` | `json` 1.0.0 | The text, after checking it is one unambiguous value |
| `zip` | `zip_listing` 1.0.0 | Members with path, digest, size |
| `tar` | `tar_listing` 1.0.0 | The same, uncompressed tar only |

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
   An archive listing is only checked for form, so `worker_job` refuses archives: a listing from a worker
   could not be compared without unpacking the archive outside it.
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
| `seconds` | 10 | Parsing time |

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
| `expansion_exceeded`, `too_many_members`, `output_too_large` | Over a limit |
| `time_exceeded` | Too slow. The only reason that may be tried again |
| `unexpected_output`, `output_incomplete`, `not_reproducible` | The parser's output is wrong |
| `parser_failed` | Any other failure |

## Limits of this module

- Zip extra fields are allowed and not reported, because common tools write them. They can carry data.
- Tar must be plain `ustar`. Older and GNU headers are refused.
- Python's own `zipfile`, `tarfile`, `zlib` and `json` read the input. A flaw there is not contained.
- Time is checked between steps. One long step, such as reading a large JSON value, is not interrupted.
- Hidden characters are kept and counted. Whoever shows or uses the text must handle them.
- Parsed text is data. An instruction in it has no effect here, and must have none later.
- For JSON through a worker, a dishonest worker could accept a text that is not valid JSON.
- A withdrawal after the receipt is written does not delete the document. That is #18.
