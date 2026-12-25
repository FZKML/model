# Artifact and log bytes, switched off (#26)

`evidence.py` is what the collector would need before it may read an artifact or a log. **It is not in use:**

- Nothing in `ci_collector` imports it. A test checks this.
- It has no network, file or process access. The caller must already hold the bytes, and no part of this
  repository gets them.
- `process(…)` refuses with `processing_disabled` unless the caller passes `enabled=True`. No setting,
  environment variable or command line does that.

Turning it on is a decision for the owner. The six controls below stay open until then.

| Control | Function | What it does |
|---|---|---|
| c02 | `admit(data, trusted)` | Needs a full SHA-256 from trusted metadata. A digest sent with the bytes is not even a parameter |
| c04 | `expand(archive, …)` | Lists the ZIP with the strict reader of `src/parsing/`, then returns the content only if every member passed. In memory |
| c05 | `Redactor`, `persist(chunks, secrets, write)` | Only whole, masked lines are written, so a secret cannot hide between two chunks |
| c09 | `finish(exit_code, report)` | The exit code survives a report that raises, exits or never returns |
| c10 | `identify(assertions)` | The id comes from file, suite and name. A repeated assertion is refused |
| c11 | `match(fixture, observed)` | A result must be possible and be the one its fixture describes |

`process(receipt, artifact_id, data, …)` joins the first three for one artifact of a complete receipt, and
seals a `ci_receipt.processed`: which members were stored, the digest of the **masked** bytes, and how many lines were masked.
Nothing is written until every member has passed. The outcome is always `NO_DECISION`.

## What is masked

- The secrets the caller names, as printed, and in JSON, percent, hexadecimal and Base64 form. Each line of
  a secret with several lines counts separately.
- Known shapes: GitHub, GitLab, AWS and Slack tokens, `sk-` keys, JWTs, credentials in a URL, and whatever follows
  `password=`, `token:` and similar.
- Whole lines: private key blocks, and lines over 64 KiB.
- Colour codes and control bytes go first, because they can stand inside a secret.
- A member that is not UTF-8 text is not stored at all.

## Has this been verified?

| | |
|---|---|
| Producer tests | `python3 tools/run_tests.py test_ci_evidence` |
| The independent cases of #27 | All 46 cases of c02, c04, c05, c09, c10 and c11 pass. **The author of this code ran them**, through an adapter of their own that is not in the repository. That is a producer result |
| Real artifact or log | Never |
| Independent run and review | Not done. The published matrix still says `NOT_ASSESSED` |

## Limits

- Masking finds what it is told about or knows the shape of. A secret of another shape that nobody names is
  kept. So is one that was split over two lines, reversed, encrypted or compressed.
- A secret under 6 characters is refused, not masked. An archive inside an archive refuses the whole artifact.
- A report that kills the process, for example with `os._exit`, cannot be contained by a thread. A report that never
  returns costs its time limit, and its thread stays until the process ends.
- The bytes are unpacked in this process. Bytes from outside belong in the disposable worker of #12.
- Whether GitHub's own ZIP files satisfy the strict reader is not known.
