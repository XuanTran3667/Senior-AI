# UASE Architecture

UASE separates **objective verification**, **heuristic assessment**, **stateful storage**, and **external adapters** into explicit layers so untrusted inputs cannot silently gain execution privileges or corrupt user workspaces.

## System Overview

```mermaid
flowchart TB
    CLI["CLI (src/uase/cli.py) & Meta-Skill (.agents/skills/uase-manager)"]
    API["Python Modules (src/uase/modules/)"]
    SEC["Security & Guards (src/uase/security/)"]
    CORE["Core & Storage (src/uase/core/)"]
    ADP["Adapters (src/uase/adapters/)"]

    CLI --> API
    API --> SEC
    API --> CORE
    API --> ADP
    ADP --> CORE
    ADP --> SEC

    subgraph Modules
        DISC["DiscoveryService"]
        ANL["Analyzer"]
        CRE["SkillCreator"]
        EDT["SkillEditor"]
        TST["TestingService & EvalViewer"]
        CMP["CompatibilityEngine"]
        INS["SafeInstaller"]
        REG["SkillsRegistry"]
        MON["UpdateChecker"]
    end

    subgraph Stores["Isolated Data Stores (UasePaths.data_dir)"]
        RDB["registry.db (SQLite FTS5)"]
        UDB["updates.db (ETag & History)"]
        IJ["installs.json (Install Journal)"]
        SKD["skills/ (Versioned Copies & _linked/)"]
        BKD["backups/ (edits/, installs/, pre-restore-*)"]
    end

    REG --> RDB
    REG --> SKD
    REG --> BKD
    MON --> UDB
    INS --> IJ
    INS --> BKD
    EDT --> BKD
```

## Layer & Module Ownership

### 1. Core (`src/uase/core/`)
- `config.py`: `UasePaths.resolve(data_dir)` resolves `data_dir` from explicit argument, `UASE_DATA_DIR`, or `<repo_root>/data`, isolating `registry.db`, `skills/`, `backups/`, and `cache/`.
- `models.py`: Canonical Pydantic models (`ResourceKind` with 8 distinct kinds, `DiscoveryCandidate`, `SecurityReport`, `VerifiedSkillFacts`, `SubjectiveAssessment`, `AnalysisReport`, `RegistryEntry`).
- `frontmatter.py`: YAML-safe `parse_and_validate_frontmatter()` supporting UTF-8 BOM and CRLF, rejecting executable engines (`---js`, `---javascript`, `---coffee`, `---python`), enforcing `agentskills.io` `name`/`description`/`compatibility`/`metadata` constraints.
- `hashing.py`: `sha256_bytes()` and deterministic `compute_tree_hash_v2()` (`skills-sh-tree-v2` format over sorted non-binary text files excluding `.git`, `node_modules`, `__pycache__`, `.venv`, etc.).
- `storage.py`: Shared stdlib persistence layer:
  - `atomic_write_bytes` / `atomic_write_text`: temp sibling file + `os.fsync` + `replace_with_retry`.
  - `file_lock` / `storage_operation_lock`: re-entrant in-process `threading.RLock` paired with OS-level non-blocking advisory lock (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX).
  - `sqlite_online_backup` / `sqlite_integrity_ok`: `sqlite3.Connection.backup()` and `PRAGMA integrity_check`.
  - `recover_interrupted_restore` / `recover_from_restore_journal`: shared recovery gate executed at store entry points before reads/writes.

### 2. Security (`src/uase/security/`)
- `scanner.py`: Static Zero-Trust regex scanner (`SEC-SECRET-*`, `SEC-EXFIL-*`, `SEC-CMD-*`, `SEC-INJ-*`, `SEC-UNI-*`, `SEC-YAML-*`, `SEC-PATH-*`, `SEC-PERM-*`). Always sets `scan_scope="static_analysis_only"` and `auto_execution_blocked=True`.
- `path_guard.py`: `ensure_within_base()` (including Windows `\\?\` extended-prefix normalization), `validate_archive_member()`, and `detect_symlinks()`.
- `license_check.py`: `inspect_skill_license()` separates `skill_declared`, `parent_repo_inherited`, `both_match`, `conflict`, and `none`.

### 3. Adapters (`src/uase/adapters/`)
- `sources/`: 8 discovery adapters implementing `SourceAdapter` (`skills_sh`, `github`, `huggingface`, `gitlab`, `mcp_registry`, `awesome_web`, `well_known`, `local_fs`).
- `generators/`: `GenerationProvider` protocol, offline `TemplateGenerationProvider`, and `ModelEndpointGenerationProvider` (secret-redacting HTTP provider with automatic fallback to `TemplateGenerationProvider`).
- `runners/`: `StaticRunner` (`executed=False`), `HandoffRunner` (writes `handoff_task.json`), and `SubprocessRunner` (stripped env, capped output, timeout, requires `trusted=True` or `explicit_approval=True` and clean static scan).
- `platforms/`: `DirectoryPlatformAdapter` (project/global paths, transform, dry-run preview, manifest + SHA-256 hash verification) and `ClaudeAiPackageAdapter` (`.skill` zip packaging).

### 4. Modules (`src/uase/modules/`)
- `discovery.py`: Queries selected adapters, isolates adapter failures, filters by license/platforms, deduplicates by `candidate.id`, annotates `composable_with` pairs (`NATIVE_SKILL` + `MCP_SERVER`), and ranks via normalized log adoption/endorsement weights (`NEUTRAL_POPULARITY_SCORE = 0.5`).
- `analyzer.py`: Separates `VerifiedSkillFacts`, `SubjectiveAssessment`, `unverified_claims`, and `SecurityReport`.
- `creator.py`: Builds validated progressive-disclosure Skill drafts via `from_prompt`, `from_repository`, `from_documentation`, `from_workflow`, and `from_multi_source`, then exports and validates via `export_skill`.
- `editor.py`: `SkillEditor` (`create_snapshot`, `rollback`, `propose_edits`, `optimize_skill`, `split_skill`, `merge_skills`) and read-only `diff_skills`.
- `testing.py` & `eval_viewer.py`: 4-tier `TestingService` (`L1`–`L4`) and offline zero-CDN HTML-escaped report generator.
- `registry.py`: `SkillsRegistry` managing `registry.db` (SQLite + `skills_fts`), versioned `skills/<id>/<version>/` storage, portable `.bundle.zip` export/import, and v2 backup/restore with pre-restore recovery points.
- `compatibility.py`: `CompatibilityEngine` evaluating resources across 11 `PLATFORM_SPECS` and producing `ConversionReviewReport` for rules/instructions/workflows.
- `installer.py`: `SafeInstaller` enforcing `dry_run=True` default, global/conversion/overwrite gates, atomic staging/swap, `installs.json` journal, managed-file-only `uninstall`, `rollback`, and `revalidate_installation`.
- `monitor.py`: Non-destructive `UpdateChecker`, `ChangeDetector`, and `UpdateHistoryStore` (`updates.db`).

### 5. Interfaces
- `src/uase/cli.py`: Typer CLI exposing `version` and 9 command groups (`discover`, `analyze`, `registry`, `create`, `edit`, `test`, `compatibility`, `install`, `update`).
- `.agents/skills/uase-manager/`: Workspace-only Meta-Skill guiding Antigravity agents to use real CLI flags and respect safety gates.
