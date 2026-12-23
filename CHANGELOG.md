# Changelog

All notable changes to UASE are documented in this file based on verified local repository history.

> This project is pre-release (`0.1.0`) and has not published a tagged release. Dates and remote release tags are intentionally omitted until an authorized release occurs.

## [Unreleased]

### Added
- **Foundation & Core (`15d8d4f`):** Canonical Pydantic models (`ResourceKind`, `AnalysisReport`, `RegistryEntry`), YAML-safe frontmatter parser (`frontmatter.py`), `skills-sh-tree-v2` deterministic hashing (`hashing.py`), path/archive traversal guards (`path_guard.py`), SPDX skill vs. parent-repo license analyzer (`license_check.py`), Zero-Trust static scanner (`scanner.py`), Discovery (`skills_sh`, `github`, `well_known`, `local_fs`), Facts-vs-Assessment Analyzer, SQLite FTS5 Registry, `SkillCreator` (5 creation modes + `ModelEndpointGenerationProvider` with offline template fallback), and `SkillEditor` (optimize, split, merge, diff, snapshot, rollback).
- **4-Tier Evaluation & Expanded Discovery (`575ac72`):** `TestingService` (`L1`–`L4` evaluation and regression alerts), Windows-safe `StaticRunner`, `HandoffRunner`, and gated `SubprocessRunner`, zero-CDN XSS-safe static HTML viewer (`eval_viewer.py`), and 4 source adapters (`huggingface`, `gitlab`, `mcp_registry`, `awesome_web`).
- **Compatibility, Safe Installer & Update Monitor (`65676e2`):** `CompatibilityEngine` across 11 platform specs, capability-honest `DirectoryPlatformAdapter` and `ClaudeAiPackageAdapter`, `SafeInstaller` (dry-run default, global guard, atomic staging/swap, managed-file uninstall, backup/rollback), and non-destructive `UpdateChecker` (`LocalPathUpdateAdapter`, `GitHubUpdateAdapter`, `GitLabUpdateAdapter`, `updates.db` history and ETag cache).
- **Antigravity Hardening & Workspace Meta-Skill (`b1bb8b2`, `17de159`):** Differentiated `antigravity`, `antigravity_app`, `antigravity_ide`, and `antigravity_cli` surfaces, semantic `ConversionReviewReport` for rules/instructions/workflows (`--allow-conversion`), Workspace-only `.agents/skills/uase-manager/` Meta-Skill, and initial Antigravity closed-loop E2E tests.
- **Stabilization, Concurrency & Integration Checkpoint (`5247c5f`):**
  - Shared persistence module (`src/uase/core/storage.py`) providing atomic temp-file writes, re-entrant cross-process file locks (`msvcrt`/`fcntl`), `sqlite3.Connection.backup()` online backups, `PRAGMA integrity_check`, and crash-recoverable restore journals (`recover_interrupted_restore`).
  - Backup v2 schema (`uase-backup-manifest.json` with SHA-256 file inventory, `updates.db`, `installs.json`, optional snapshots, `external_targets_included: false`), path rebinding on cross-`data_dir` restore, and mandatory `revalidate_installation()` gate for restored external targets.
  - Portable privacy-safe skill bundle export/import (`--overwrite`, `--allow-flagged`, `--allow-hash-mismatch` opt-in).
  - Normalized log-scale Discovery popularity scoring (`NEUTRAL_POPULARITY_SCORE = 0.5`), strict `--platform` compatibility filtering (`--include-unknown-platform` opt-in), and full CLI coverage (`registry tag|archive|export|import`, `edit diff`, `create from-docs|from-workflow`).
  - Seven E-Plus.3 end-to-end integration test suites (`tests/integration/test_eplus3_*.py`).
- **Phase F Documentation & CI Preparation:** Project `README.md`, `docs/` architecture and operational guides, cross-platform GitHub Actions CI workflow (`.github/workflows/ci.yml`), and clean-environment packaging verification.

### Fixed
- **Verification & Integrity (`5247c5f`):** `DirectoryPlatformAdapter.verify_installation` now validates manifest JSON, `managed_by`, `platform_id`, path containment, and SHA-256 `managed_file_hashes` (`mismatched_files`); `SkillsRegistry.register_skill_dir` rejects `NATIVE_SKILL` entries with missing `SKILL.md` or invalid frontmatter.
- **Discovery & Update Monitoring (`5247c5f`):** Fixed `DiscoveryService` license filtering when `item.license` is missing; fixed `ChangeDetector` missing removed dependencies when `snapshot.dependencies` becomes empty and missing `SKILL.md` removal in `structure_changed`; hardened `GitHubUpdateAdapter` `Retry-After` and non-dict JSON handling.
- **Windows Path Guard & Creator/CLI Validation (`5247c5f` + Phase F):** Fixed Windows Python 3.15 `\\?\` extended-length prefix mismatch in `ensure_within_base` under concurrent process execution; added empty-input validation in `SkillCreator.from_documentation`/`from_workflow`; added `--data-dir` to `edit rollback`; enforced `--approve-exec` upfront on `uase test run --runner subprocess`; standardized clean exit-code-`2` error reporting on `create from-prompt`, `create from-repo`, `registry restore`, `edit optimize`, and `edit rollback`.

### Security
- Preserved Zero-Trust defaults across all phases: static-only security scans never elevate `EvalStatus` to `verified_functional`; critical findings in mixed-severity updates are never downgraded; global installs, rule-to-skill scope conversions, hash mismatches, and subprocess execution require explicit opt-in flags.
