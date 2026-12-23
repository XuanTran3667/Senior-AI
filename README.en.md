# Universal AI Skills Ecosystem (UASE)

UASE is a vendor-neutral Python toolkit and CLI (`uase`) for managing the full lifecycle of AI Skills (`SKILL.md` packages and related agent resources) safely across Antigravity and other AI coding platforms.

> **Status:** Pre-release development (`0.1.0`). All automated unit and end-to-end integration tests pass offline using temporary directories, local fixtures, and `httpx.MockTransport` test doubles. Live external network services and Antigravity App UI interactions are not verified by automated tests; see [Limitations](docs/limitations.md).

## Problem Statement

AI Skills are distributed across heterogeneous registries, repositories, and Markdown rule files with inconsistent metadata, implicit licenses, platform-specific formats, and untrusted scripts. Installing or updating them directly risks prompt injection, data exfiltration, path traversal, broken compatibility, or silent overwrite of user customizations.

UASE enforces a Zero-Trust, capability-honest lifecycle:

1. **Discover** candidates across 8 source adapters while keeping `ResourceKind` types and `unknown` platform compatibility distinct.
2. **Analyze** directories into verified facts, heuristic quality assessments, license scope (skill vs. parent repo), and static security findings.
3. **Create & Edit** progressive-disclosure Skills from prompts, repositories, docs, or workflows, with automatic snapshots, read-only diffs, split/merge, and integrity-checked rollback.
4. **Evaluate (4-Tier)** via `L1` structural, `L2` quality/contradictions/security, `L3` controlled runners (`StaticRunner`, `HandoffRunner`, gated `SubprocessRunner`), and `L4` benchmark/regression checks, plus a zero-CDN static HTML viewer.
5. **Check Compatibility & Install Safely** across Antigravity (`antigravity`, `antigravity_app`, `antigravity_ide`, `antigravity_cli`), Claude Code, Claude.ai (`.skill` zip), Cursor, Windsurf, VS Code Copilot, Gemini CLI, and generic AgentSkills.io workspaces—defaulting to dry-run previews, backups, SHA-256 manifest verification, and managed-file-only uninstall.
6. **Monitor Updates & Backup/Restore** non-destructively via ETag conditional requests (`updates.db`) and manifest-verified v2 zip backups with a crash-recoverable restore journal.

## High-Level Architecture

- **`uase.core`:** Configuration (`UasePaths`), canonical Pydantic models, YAML-safe frontmatter parser, deterministic `skills-sh-tree-v2` hashing, and shared persistence/locking/SQLite backup/recovery (`storage.py`).
- **`uase.security`:** Zero-Trust static scanner (`SEC-*` rules), path traversal & archive zip-slip guards, and SPDX skill-vs-parent license inspection.
- **`uase.adapters`:** 8 Discovery source adapters, model-agnostic `GenerationProvider` (with offline template fallback), 3 evaluation runners, and capability-honest platform adapters.
- **`uase.modules`:** Discovery, Analyzer, Creator, Editor, 4-Tier Testing, Static Eval Viewer, SQLite FTS5 Registry, Compatibility Engine, SafeInstaller, and Update Monitor.
- **Interfaces:** Typer CLI (`uase`), Python API (`uase.*`), and Workspace-only Meta-Skill (`.agents/skills/uase-manager/`).

## Installation & Quick Examples

Requires Python `>=3.12`. See [Installation](docs/installation.md) for Windows and Linux setup.

```powershell
# Windows PowerShell (from repository root)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\uase.exe --help
```

```bash
# Linux / macOS
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/uase --help
```

Common lifecycle commands (pass `--data-dir <path>` or `UASE_DATA_DIR` to isolate storage):

```bash
uase version
uase discover "pytest" --sources local_fs,github --platform antigravity --json
uase analyze path/to/skill --json
uase create from-docs my-skill --goal "Run checks" --doc guide.md --out ./staging --json
uase edit diff ./before-skill ./after-skill --json
uase test run path/to/skill --runner static --html-out eval_review.html --json
uase compatibility matrix path/to/skill
uase install preview path/to/skill --platform antigravity --workspace .
uase registry add path/to/skill --data-dir ./uase-data
uase update check my-skill --data-dir ./uase-data
```

## Testing

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q
.\.venv\Scripts\python.exe -B -m compileall -q src/uase
```

## Documentation

- [Architecture](docs/architecture.md) — module boundaries, data flow, and storage contracts
- [Installation](docs/installation.md) — Windows/Linux setup and troubleshooting
- [Development Guide](docs/development.md) — tests, conventions, and verification workflow
- [User Guide](docs/user-guide.md) — end-to-end lifecycle walkthroughs
- [CLI Reference](docs/cli-reference.md) — all 9 command groups, flags, defaults, and exit codes
- [Adapters](docs/adapters.md) — all 8 discovery adapters and test-double boundaries
- [Compatibility Matrix](docs/compatibility.md) — platform specs, levels, and conversion review
- [Security Model](docs/security-model.md) — Zero-Trust scanning, gates, and static boundaries
- [Backup & Recovery](docs/backup-recovery.md) — backup v2 schema, restore journal, and revalidation
- [Testing & Evaluation](docs/testing-and-evaluation.md) — L1–L4 tiers, runners, and HTML viewer
- [Troubleshooting](docs/troubleshooting.md) — common setup, lock, and recovery issues
- [Limitations](docs/limitations.md) — verified scope, mock boundaries, and deferred items
- [Changelog](CHANGELOG.md) — verified unreleased development history
- [License](LICENSE) (`MIT`) and [Third-Party Notices](THIRD_PARTY_NOTICES.md)
