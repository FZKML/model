# Review packet: software

**No reviewer is appointed for this domain, and no review has taken place.** Written by an engineering
session of the author, to prepare a review. How to use it: [README](README.md).

## Question

Is this code correct and maintainable as ordinary engineering: do modules do what their documents say, and would the tests notice if they stopped?

## Revision under review

| Repository | Commit |
|---|---|
| FZKML/model | `4409df2cb6384ae2ef55a8350ea3100f6690d3ec` |

A review covers these commits only.

## Scope in this repository

- `.gitattributes`
- `.gitignore`
- `README.md`
- `docs/`
- `schemas/`
- `src/`
- `tests/`

## Expertise needed

Python with SQLite and JSON Schema. Reading a mid-sized code base critically.

## Evidence to inspect first

| Repository | Path | What it is |
|---|---|---|
| model | `README.md` | entry point |
| model | `docs/contracts/envelope.md` | record format |
| model | `docs/architecture/module-ownership.md` | who owns what |
| model | `src/repo_index/index.py` | symbol index, a large module |
| model | `tests/support.py` | test conventions |

## Reproduce

```bash
git checkout 4409df2cb6384ae2ef55a8350ea3100f6690d3ec
python3 -m pip install --require-hashes -r requirements.txt
python3 tools/check.py
```

## Accept only if

1. The full check passes on a clean checkout at the pinned revision.
2. For three modules of the reviewer's choice, breaking a documented rule fails a test.
3. Each schema refuses unknown fields, and published schemas have not changed since.

If any of these cannot be shown, the decision is `FAIL` or `NO_DECISION`.

## Known limits

- Everything runs on synthetic fixtures. Nothing has run under load or for long.
- Module authors wrote their own tests.
- A SQLite file on one host is assumed throughout.
