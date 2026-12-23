# UASE Verified CLI Reference

Invoke via `.\.venv\Scripts\uase.exe` inside `${UASE_WORKSPACE}`. Always run `<command> --help` if unsure of options.

## 1. Discovery & Analysis
- `uase discover "<query>" [--sources <ids>] [--kind <resource_kind>] [--platform <id>] [--include-unknown-platform] [--language <lang>] [--license <spdx>] [--well-known <url>] [--limit N] [--json]`
  - Registered sources: `skills_sh`, `github`, `huggingface`, `gitlab`, `mcp_registry`, `awesome_web`, `well_known`, `local_fs`.
- `uase analyze <skill-dir> [--json]`

## 2. Creation & Editing
- `uase create from-prompt "<name>" --goal "<goal>" [--trigger "<phrase>"] [--out <parent-dir>] [--license MIT] [--json]`
- `uase create from-repo <repo-dir> [--out <parent-dir>] [--name <name>]`
- `uase create from-docs "<name>" --goal "<goal>" --doc <file> [--doc <file> ...] [--out <parent-dir>] [--trigger "<phrase>"] [--license MIT] [--json]`
- `uase create from-workflow <workflow-file> [--out <parent-dir>] [--name <name>] [--goal "<goal>"] [--json]`
- `uase edit optimize <skill-dir> [--data-dir <dir>]`
- `uase edit diff <before-dir> <after-dir> [--json]` (read-only)
- `uase edit rollback <snapshot-dir> [--target <skill-dir>] [--data-dir <dir>]`

## 3. Testing & Evaluation (4 Tiers)
- `uase test run <skill-dir> [--runner static|handoff|subprocess] [--approve-exec] [--dataset <evals.json>] [--handoff-dir <dir>] [--html-out <review.html>] [--json]`

## 4. Compatibility & Safe Installer
- `uase compatibility matrix [<target-path>] [--kind <resource_kind>] [--json]`
- `uase compatibility check <target-path> --platform <id> [--kind <resource_kind>] [--json]`
  - Platforms: `antigravity`, `antigravity_app`, `antigravity_ide`, `antigravity_cli`, `claude_code`, `claude_ai`, `cursor`, `windsurf`, `vscode_copilot`, `gemini_cli`, `agentskills_generic`.
- `uase install preview <source-path> --platform <id> [--scope project|global] [--workspace <dir>] [--out <dir>] [--data-dir <dir>] [--json]`
- `uase install apply <source-path> --platform <id> [--scope project|global] [--workspace <dir>] [--out <dir>] [--dry-run|--apply] [--allow-global] [--allow-overwrite] [--conflict abort|backup_and_replace|rename] [--mode copy|symlink] [--allow-conversion] [--data-dir <dir>]`
- `uase install verify <target-path> --platform <id>`
- `uase install rollback <backup-dir> [--data-dir <dir>]`
- `uase install uninstall <target-dir> --platform <id> [--data-dir <dir>]`

## 5. Registry & Update Monitor
- `uase registry add <skill-dir> [--id <id>] [--version 0.1.0] [--source <src>] [--url <url>] [--category <cat>] [--tags <csv>] [--allow-flagged] [--data-dir <dir>]`
- `uase registry search ["<query>"] [--category <cat>] [--tag <tag>] [--include-archived] [--data-dir <dir>] [--json]`
- `uase registry tag <skill-id> --tags <csv> [--data-dir <dir>] [--json]`
- `uase registry archive <skill-id> [--unarchive] [--data-dir <dir>] [--json]`
- `uase registry export <skill-id> <dest-zip> [--overwrite] [--data-dir <dir>] [--json]`
- `uase registry import <bundle-zip> [--overwrite] [--allow-flagged] [--allow-hash-mismatch] [--data-dir <dir>] [--json]`
- `uase registry backup [--dest <zip>] [--snapshots|--no-snapshots] [--data-dir <dir>]`
- `uase registry restore <backup-zip> [--data-dir <dir>]`
- `uase update check [<skill-id>] [--data-dir <dir>] [--no-etag]`
- `uase update report <skill-id> [--data-dir <dir>]`
- `uase update history [<skill-id>] [--limit 20] [--data-dir <dir>]`
