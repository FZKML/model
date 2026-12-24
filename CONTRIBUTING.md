# Contributing

Claim an issue with a comment naming your branch and scope, and check
[module ownership](docs/architecture/module-ownership.md) first. Keep each pull request to one
issue and use the template. Say `Closes` only when the issue's acceptance criteria are met,
independent review included.

## Checks

```bash
python3 tools/check.py
```

It must pass. Never skip, disable or loosen a test to get there.

## Sign-off

This repository follows the Developer Certificate of Origin 1.1, like FZKML/fzkml. Read the
verbatim [DCO](DCO), then sign each commit with your own name and an address you may publish:

```bash
git commit -s
```

Never sign for someone else. An agent cannot certify the DCO, so agent-written commits arrive
without a sign-off. How a maintainer certifies them is an open maintainer decision; until it is
made, such pull requests are not ready to merge.

## Dependencies

- Prefer the standard library. Each new dependency needs an issue that says why.
- Pin exact versions in `requirements.in` and lock hashes in `requirements.txt`.
- Reuse the version FZKML/fzkml already uses where there is one.
- No dependency may download anything at run time, or run code from a repository, model or dataset.
- Update the table below in the same pull request.

| Package | Version | Licence | Why |
|---|---|---|---|
| jsonschema | 4.26.0 | MIT | JSON Schema 2020-12 validation |
| referencing | 0.37.0 | MIT | Offline `$ref` resolution |
| jsonschema-specifications | locked | MIT | Transitive: meta-schemas |
| attrs | locked | MIT | Transitive |
| rpds-py | locked | MIT | Transitive |
| typing-extensions | locked, Python < 3.13 | PSF-2.0 | Transitive |

Regenerate the lock file with:

```bash
uv pip compile --universal --python-version 3.11 --generate-hashes requirements.in -o requirements.txt
```

## Licensing

Original code, schemas and documentation are contributed under [Apache-2.0](LICENSE). Identify
anything copied, adapted or generated, with its source, terms and changes. Do not add material
with unknown or incompatible terms: public visibility is not a licence. Third-party files keep
their own notices.

`LICENSE` and `DCO` are byte-exact copies of the files in FZKML/fzkml at
`43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf`.
