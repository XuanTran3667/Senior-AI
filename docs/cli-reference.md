# CLI Reference

Invoke via `uase` (or `.\.venv\Scripts\uase.exe` on Windows / `.venv/bin/uase` on Linux).
Run `uase <command> --help` for live schema output. The concise workspace Meta-Skill summary lives in [cli-reference.md](../.agents/skills/uase-manager/references/cli-reference.md).

## Global Conventions

- **Data directory isolation:** Commands accepting `--data-dir <path>` resolve via `UasePaths.resolve(data_dir)` (`--data-dir` > `UASE_DATA_DIR` > `<repo_root>/data`).
- **Exit codes:**
  - `0` — Success.
  - `1` — Verification failure (`install verify` mismatch/missing files) or missing target record (`registry tag`/`archive`/`export`, `update report`).
  - `2` — Blocked by security/approval gate, invalid option/input, missing required file, conflict without override, or restore/edit failure.

## Top-Level Commands

### `uase version`
Print installed UASE version (`uase 0.1.0`).

### `uase discover`
```text
uase discover <query> [--sources <csv>] [--kind <ResourceKind>] [--platform <id> ...] [--include-unknown-platform] [--language <lang>] [--license <spdx>] [--well-known <url> ...] [--limit 15] [--json]
```
- `--sources`: Comma-separated adapter IDs (`skills_sh`, `github`, `huggingface`, `gitlab`, `mcp_registry`, `awesome_web`, `well_known`, `local_fs`). Unknown IDs exit `2`.
- `--platform`: Repeatable or comma-separated platform IDs. Excludes incompatible and `unknown` candidates unless `--include-unknown-platform` is set.
- `--limit`: `1..50` (default `15`).

### `uase analyze`
```text
uase analyze <skill_path> [--json]
```
Static analysis separating `verified_facts`, `assessments`, `unverified_claims`, and `security` (`scan_scope="static_analysis_only"`).

## Command Groups

### `uase create`
- `uase create from-prompt <name> --goal <goal> [--out .] [--trigger <phrase> ...] [--license MIT] [--json]`
- `uase create from-repo <repo_path> [--out .] [--name <name>]`
- `uase create from-docs <name> --goal <goal> --doc <file> [--doc <file> ...] [--out .] [--trigger <phrase> ...] [--license MIT] [--json]`
- `uase create from-workflow <workflow_path> [--out .] [--name <name>] [--goal <goal>] [--json]`
- Invalid inputs, missing paths, path escapes, or existing destination directories (`overwrite=False`) exit `2`.

### `uase edit`
- `uase edit optimize <skill_path> [--data-dir <dir>]` — Snapshots before editing, outputs JSON diff summary. Invalid paths/missing `SKILL.md` exit `2`.
- `uase edit diff <before_dir> <after_dir> [--json]` — Strictly read-only file and unified text diff.
- `uase edit rollback <snapshot_dir> [--target <dir>] [--data-dir <dir>]` — Verifies snapshot manifest and `tree_hash_v2` before restoring; corrupted snapshots/invalid paths exit `2`.

### `uase test`
- `uase test run <skill_path> [--runner static|handoff|subprocess] [--approve-exec] [--dataset <evals.json>] [--handoff-dir <dir>] [--html-out <path>] [--json]`
- `--runner` defaults to `static`.
- `--runner subprocess` is blocked (exit `2`) unless `--approve-exec` is explicitly passed.

### `uase compatibility`
- `uase compatibility matrix [<target_path>] [--kind <ResourceKind>] [--json]` — Lists all 11 `PLATFORM_SPECS` when `<target_path>` is omitted, or evaluates `<target_path>` across all platforms.
- `uase compatibility check <target_path> --platform <id> [--kind <ResourceKind>] [--json]`

### `uase install`
- `uase install preview <source_path> --platform <id> [--scope project|global] [--workspace <dir>] [--out <dir>] [--data-dir <dir>] [--json]` — Dry-run only.
- `uase install apply <source_path> --platform <id> [--scope project|global] [--workspace <dir>] [--out <dir>] [--dry-run|--apply] [--allow-global] [--allow-overwrite] [--conflict abort|backup_and_replace|rename] [--mode copy|symlink] [--allow-conversion] [--data-dir <dir>]`
  - Defaults to `--dry-run`; pass `--apply` to mutate target files.
  - Global scope requires `--allow-global`; rule/instruction conversions require `--allow-conversion`.
- `uase install verify <target_path> --platform <id>` — Verifies `.uase-install-manifest.json`, `platform_id`, managed file presence, and SHA-256 `managed_file_hashes`; exits `1` if `verified=False`.
- `uase install rollback <backup_dir> [--data-dir <dir>]`
- `uase install uninstall <target_dir> --platform <id> [--data-dir <dir>]` — Removes only verified UASE-managed files.

### `uase registry`
- `uase registry add <skill_path> [--id <id>] [--version 0.1.0] [--source local] [--url <url>] [--category general] [--tags <csv>] [--allow-flagged] [--data-dir <dir>]` — Blocks security findings (`--allow-flagged` overrides) and invalid `SKILL.md` frontmatter (exit `2`).
- `uase registry search [<query>] [--category <cat>] [--tag <tag>] [--include-archived] [--data-dir <dir>] [--json]`
- `uase registry tag <skill_id> --tags <csv> [--data-dir <dir>] [--json]`
- `uase registry archive <skill_id> [--unarchive] [--data-dir <dir>] [--json]`
- `uase registry export <skill_id> <dest_zip> [--overwrite] [--data-dir <dir>] [--json]` — Strips local machine paths; blocks overwrite unless `--overwrite` is passed.
- `uase registry import <bundle_zip> [--overwrite] [--allow-flagged] [--allow-hash-mismatch] [--data-dir <dir>] [--json]` — Enforces zip-slip, duplicate, hash, and Zero-Trust gates.
- `uase registry backup [--dest <zip>] [--snapshots|--no-snapshots] [--data-dir <dir>]` — `--snapshots` enabled by default.
- `uase registry restore <backup_zip> [--data-dir <dir>]` — Validates archive checksums and SQLite integrity before restore; exits `2` on invalid/corrupted backup or failed recovery.

### `uase update`
- `uase update check [<skill_id>] [--data-dir <dir>] [--no-etag]` — Read-only upstream check; writes report/ETag to `updates.db` and never overwrites installed/stored Skills.
- `uase update report <skill_id> [--data-dir <dir>]` — Prints latest stored report (exits `1` if none).
- `uase update history [<skill_id>] [--limit 20] [--data-dir <dir>]`
