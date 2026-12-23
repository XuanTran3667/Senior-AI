<p align="center">
  <img src="docs/assets/senior-ai-banner.svg" width="100%" alt="Senior AI — Universal AI Skills Ecosystem">
</p>

<div align="center">

# Senior AI

**A local-first, safety-first toolkit for the AI skill lifecycle.**

[![CI](https://github.com/XuanTran3667/Senior-AI/actions/workflows/ci.yml/badge.svg)](https://github.com/XuanTran3667/Senior-AI/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](https://github.com/XuanTran3667/Senior-AI/blob/main/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-49a078.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-0.1.0%20pre--release-e8a838)](docs/limitations.md)

[Quick start](#quick-start) · [Capabilities](#capabilities) · [Architecture](#architecture) · [Documentation](#documentation) · [Tiếng Việt](README.vi.md)

</div>

> **Development preview.** Senior AI is a Python toolkit and command-line interface, not an AI model or a hosted chatbot. The current version is 0.1.0. Live external APIs and Antigravity App UI remain unverified; see [verification boundaries](docs/limitations.md).

## Overview

AI skills, repositories, rules and workflows are distributed across different registries and coding platforms. Installing them manually can create compatibility problems, unclear licensing, unsafe execution and unintended changes to a user's workspace.

Senior AI, also known as **UASE** (Universal AI Skills Ecosystem), brings discovery, inspection, authoring, evaluation, installation and maintenance into one consistent workflow. It separates verifiable facts from heuristic recommendations, preserves unknown compatibility instead of assuming support, and defaults to inspection and dry runs before mutation.

## Capabilities

| Stage | What Senior AI provides |
|---|---|
| **Discover** | Eight source adapters: local filesystem, GitHub, GitLab, Hugging Face, skills.sh, MCP Registry, curated web lists and well-known endpoints. |
| **Analyze** | Validate Skill metadata, frontmatter and links; inspect license scope and identify static security findings. |
| **Create & edit** | Generate progressive-disclosure Skill drafts from prompts, repositories, documentation or workflows; snapshot, diff, optimize, split, merge and roll back. |
| **Evaluate** | Four tiers of structural, quality/security, controlled-runner and regression checks; a static offline HTML report viewer. |
| **Compatibility & install** | Eleven platform specifications, conversion reviews, dry-run previews, content-integrity manifests, backups and managed-file-only uninstall. |
| **Registry & update** | SQLite FTS5 search, versioned local storage, read-only update checks, export/import and journaled backup/restore. |

Canonical `uase` commands and the workspace-only Meta-Skill are retained so the original workflows continue to work.

## Quick start

Install from source using Python 3.12 or newer. No service subscription or model API key is required for local static workflows.

### 1. Install

```bash
git clone https://github.com/XuanTran3667/Senior-AI.git
cd Senior-AI
```

<details open>
<summary><b>Windows (PowerShell)</b></summary>

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\uase.exe version
.\.venv\Scripts\uase.exe --help
```
</details>

<details>
<summary><b>Linux / macOS</b></summary>

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/uase version
.venv/bin/uase --help
```
</details>

### 2. Run a local example

Use the `uase` executable from the virtual environment (activate it or use the full path above).

```bash
uase analyze examples/skills/review-checklist --json
uase test run examples/skills/review-checklist --runner static --json
uase compatibility matrix examples/skills/review-checklist
```

These inspection-only commands do not install a skill or execute untrusted scripts. The example is included in the repository and can be used without external APIs. State-changing commands should use an isolated data directory.

### 3. Preview before installing

```bash
uase install preview examples/skills/review-checklist --platform antigravity --workspace . --data-dir ./scratch/uase
```

This previews the proposed workspace changes. Review the compatibility report and file operations before authorizing apply. See [User guide](docs/user-guide.md) for the full lifecycle, including backup and rollback.

## Architecture

```mermaid
flowchart LR
  A["CLI / Python API / Meta-Skill"] --> D["Discover & Analyze"]
  D --> C["Create & Edit"]
  C --> E["Evaluate L1–L4"]
  E --> P["Compatibility & Preview"]
  P --> I["Explicit Install"]
  I --> R["Registry & Update"]
  S["Core / Security / Path Guards"] -.-> D
  S -.-> E
  S -.-> I
  R --> B["SQLite / versioned skills / backups"]
```

```text
Senior-AI/
├── src/uase/
│   ├── core/          # Models, configuration, hashing, storage
│   ├── security/      # Static scan, licensing, path validation
│   ├── adapters/      # Discovery, generation, execution, platforms
│   ├── modules/       # Lifecycle services
│   └── cli.py         # Typer CLI
├── .agents/skills/    # Workspace-only uase-manager Meta-Skill
├── examples/          # Runnable local sample
├── tests/             # Unit and integration tests
├── docs/              # User and technical documentation
└── .github/           # CI, issue and pull request templates
```

Detailed explanation: [Architecture](docs/architecture.md) · [Platform compatibility](docs/compatibility.md) · [Security model](docs/security-model.md).

## Safety and scope

- Static scanners detect known patterns; they are **not** a proof of runtime safety.
- Unknown compatibility and ambiguous licensing are not silently accepted.
- The installer defaults to dry runs. Apply, conversion and global installation have explicit gates.
- The subprocess runner is **not an OS sandbox**; never run untrusted code merely because a test or scanner passed.
- Update checking is non-destructive by design. User state and credentials do not belong in this repository.

Read [SECURITY.md](SECURITY.md) for vulnerability reporting and [limitations](docs/limitations.md) for the distinction between implemented logic, mocked endpoints and unverified live integrations.

## Testing

```bash
python -B -m compileall -q src/uase
python -B -m pytest -p no:cacheprovider -q
```

GitHub Actions runs the offline suite on Ubuntu and Windows, with Python 3.12 and 3.13. The restored baseline passed 76 tests locally and all four CI configurations. The live CI badge above reflects subsequent runs; it does not verify live network services, UI integrations, or every platform's real installation experience.

## Documentation

| Start here | Technical reference |
|---|---|
| [Installation](docs/installation.md) | [Architecture](docs/architecture.md) |
| [User guide](docs/user-guide.md) | [Adapters](docs/adapters.md) |
| [CLI reference](docs/cli-reference.md) | [Testing & evaluation](docs/testing-and-evaluation.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Security model](docs/security-model.md) |
| [Development](docs/development.md) | [Backup & recovery](docs/backup-recovery.md) |
| [Limitations](docs/limitations.md) | [Compatibility matrix](docs/compatibility.md) |

## Roadmap and project status

The source includes the Foundation/D1 through E+ development work and production-readiness documentation. This public preview makes the existing code available for inspection, local use and contributions; it does not declare stable production readiness.

Near-term work should focus on reproducible real-platform validation, live-adapter compatibility, storage and recovery robustness, and clear release criteria. See [CHANGELOG.md](CHANGELOG.md) and [project verification](docs/recovery/README.md).

## Contributing & license

Contributions are welcome within the documented safety boundaries. Start with [CONTRIBUTING.md](CONTRIBUTING.md), [Development guide](docs/development.md), and the issue templates.

This project is licensed under the [MIT License](LICENSE). Third-party components and notices are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

<p align="center"><sub>Senior AI • Universal AI Skills Ecosystem • Open-source development preview</sub></p>
