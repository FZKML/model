# FZKML Intelligence

Evidence-governed engineering assistant for the independently released FZKML
Core ([FZKML/fzkml](https://github.com/FZKML/fzkml)) and FZKML OS
([FZKML/fzkml-os](https://github.com/FZKML/fzkml-os)).

**Status: contract design, unqualified.** Nothing here is released, independently
reviewed or authorized to acquire, train, execute or deploy. Everything runs on
synthetic fixtures. Work is tracked in [#1](https://github.com/FZKML/model/issues/1).

## Run the checks

Python 3.11 or later. Installing the pinned validator needs a package index once.
After that everything is offline, and the tools refuse network use.

```bash
python3 -m pip install --require-hashes -r requirements.txt
```

```bash
python3 tools/check.py
```

## Find your way

| Need | Read |
|---|---|
| Record format, digests, versions, failure codes | [docs/contracts/envelope.md](docs/contracts/envelope.md) |
| Synthetic fixtures | [docs/contracts/fixtures.md](docs/contracts/fixtures.md) |
| Rehearsing merges before they happen | [docs/contracts/integration.md](docs/contracts/integration.md) |
| Which issue owns which path | [docs/architecture/module-ownership.md](docs/architecture/module-ownership.md) |
| Decisions and their reasons | [docs/adr/](docs/adr/) |
| Evidence receipts | [docs/evidence/README.md](docs/evidence/README.md) |
| Contributing, sign-off, dependencies, licences | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Reporting a vulnerability | [SECURITY.md](SECURITY.md) |
| Rules for agent sessions | [AGENTS.md](AGENTS.md) |
