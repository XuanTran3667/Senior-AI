# Installation

## Supported Python & Dependencies

Declared in `pyproject.toml`:
- **Python:** `>=3.12` (verified locally on Python `3.15.1` on Windows; CI matrix tests `3.12` and `3.13` on Windows and Ubuntu—see [CI status](limitations.md)).
- **Runtime dependencies:** `httpx>=0.27.0`, `pydantic>=2.7.0`, `pyyaml>=6.0.1`, `rich>=13.7.0`, `typer>=0.12.0`.
- **Dev/test extras (`[dev]`):** `pytest>=8.0.0`, `pytest-asyncio>=0.23.0`.

## Clean Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

For runtime-only installation (without test dependencies):

```powershell
.\.venv\Scripts\python.exe -m pip install .
```

## Clean Setup (Linux / macOS)

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"
```

## Verify Installation

```powershell
.\.venv\Scripts\uase.exe --help
.\.venv\Scripts\uase.exe version
.\.venv\Scripts\python.exe -B -c "import uase, uase.core.storage; print(uase.__version__)"
```

On Linux/macOS, invoke `.venv/bin/uase --help` and `.venv/bin/uase version`.

## Updating an Existing Editable Installation

When source files or `pyproject.toml` metadata change in an existing checkout:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]" --no-deps
```

Or run a full dependency refresh if `pyproject.toml` dependencies changed:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## Common Setup Failures

- **Python `< 3.12`:** Package installation fails because `requires-python = ">=3.12"` (code uses `X | Y` unions and `sys.stdlib_module_names`). Install Python 3.12 or newer.
- **`uase` command not found on PATH:** Activate `.venv` or invoke `.venv\Scripts\uase.exe` (Windows) / `.venv/bin/uase` (Linux) explicitly.
- **Offline `pip install` without cached build backend (`setuptools`):** Building from source with PEP 517 isolation requires network access to fetch `setuptools>=69.0`, or pre-installed `setuptools` with `--no-build-isolation`.
- **Accidental creation of `<repo>/data/`:** Running stateful commands without `--data-dir` or `UASE_DATA_DIR` creates a local `data/` directory (ignored by `.gitignore`). Always pass `--data-dir <temp-path>` during experimentation.
