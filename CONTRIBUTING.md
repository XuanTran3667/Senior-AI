# Contributing to Senior AI

Thank you for helping improve this development preview. Please keep contributions focused and reproducible.

## Development setup

```bash
python -m venv .venv
# Activate the virtual environment using the instructions in docs/installation.md
python -m pip install -e ".[dev]"
python -B -m compileall -q src/uase
python -B -m pytest -p no:cacheprovider -q
```

Use Python 3.12 or 3.13. All tests should use temporary directories, local fixtures and mocked external services unless a separately documented live validation is intended.

## Changes

1. Open an issue for substantial behavior changes or proposals.
2. Create a focused branch; keep implementation, tests and documentation together.
3. Add or update regression tests to cover edge cases and failure paths.
4. Describe what changed, how it was tested, and what remains unverified.
5. Submit a pull request. Avoid bundling unrelated changes.

Do not weaken dry-run defaults, authorization gates, path guards, license review, data isolation, or managed-file-only operations. Do not commit runtime databases, secrets, personal backups, or external content without a compatible license. Tests containing intentional synthetic credentials should remain clearly labeled.

For more details, see [Development](docs/development.md), [Architecture](docs/architecture.md), and [Security](SECURITY.md).
