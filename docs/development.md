# Development Guide

## Repository Layout

- `src/uase/` — package source (`core/`, `security/`, `adapters/`, `modules/`, `cli.py`).
- `tests/unit/` — unit and component regression tests (`test_*.py`).
- `tests/integration/` — end-to-end Antigravity & 7-workflow lifecycle suites (`test_antigravity_e2e.py`, `test_eplus3_*.py`).
- `.agents/skills/uase-manager/` — Workspace-only Meta-Skill (`SKILL.md`, `references/cli-reference.md`).
- `docs/` — architecture, operational, and security documentation.
- `.github/workflows/ci.yml` — cross-platform Windows + Ubuntu CI pipeline.

## Running Tests & Checks

Run the full test suite (without writing `__pycache__` or `.pytest_cache` noise):

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q
```

Run focused integration tests with slowest-duration reporting:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v --durations=10 tests/integration/
```

Run bytecode compile check across all UASE modules:

```powershell
.\.venv\Scripts\python.exe -B -m compileall -q src/uase
```

Check whitespace and diff cleanliness:

```powershell
git diff --check
```

## Test Isolation Rules

- Never hit live GitHub, GitLab, Hugging Face, AwesomeWeb, MCP Registry, `skills.sh`, or LLM APIs from automated tests. Use `httpx.MockTransport` and local `tmp_path` fixtures.
- Always isolate storage with `UasePaths.resolve(tmp_path / "data")`, `--data-dir`, or `monkeypatch.setenv("UASE_DATA_DIR", ...)`. Never run destructive tests against `<repo>/data` or `~/.gemini`.
- Never write real credentials, API tokens, or machine-specific paths into fixtures or portable test outputs.

## Design Boundaries to Preserve

- Keep Python as the sole implementation language (no Rust extensions).
- Preserve the separate stores (`registry.db`, `updates.db`, `installs.json`, `skills/`, `backups/`) and route cross-store mutations through `src/uase/core/storage.py` locks and recovery gates.
- Keep `uase-manager` Workspace-only under `.agents/skills/uase-manager/` and never create `skills.json` or Global Antigravity registrations.
