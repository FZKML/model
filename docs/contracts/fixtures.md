# Synthetic fixtures

- Generate, never hand-edit. `tests/gen/<module>.py` defines `build() -> dict[str, bytes]`, and the
  result lands in `tests/fixtures/<module>/`.
- Name files `valid/<case>.json` or `invalid/<failure_code>--<case>.json`. The checker loads each
  file and requires that exact outcome.
- Be deterministic: fixed times in 2030, no clock, randomness, environment or network.
- Be obviously synthetic: subjects start `synthetic:`, hosts end `.invalid`, addresses use
  documentation ranges. No real people, credentials, model files or excerpts.

Write fixtures:

```bash
python3 tools/fixtures.py --write
```

Check them (part of `tools/check.py`):

```bash
python3 tools/fixtures.py
```

These fixtures are record files. Test behaviour that needs state, such as a stale revision, in
`tests/test_<module>.py` instead.
