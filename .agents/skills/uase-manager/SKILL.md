---
name: uase-manager
description: >-
  Manages the full AI Skills lifecycle using the local UASE CLI (`uase`):
  discovering external skills and MCP/agent resources, analyzing structure and
  static security risks, creating or optimizing skills, running 4-tier
  evaluations, checking cross-platform compatibility, previewing and safely
  installing skills, and monitoring upstream updates. Use when the user asks to
  find, audit, build, refactor, test, convert, install, or update AI Skills
  across Antigravity, Claude Code, Claude.ai, Cursor, Windsurf, Copilot, or
  Gemini CLI. Don't use for general application coding unrelated to AI Skills
  management.
license: MIT
metadata:
  platforms: antigravity, antigravity_app, antigravity_ide, antigravity_cli
  version: "0.1.0"
---

# UASE Manager

Use this skill to operate the **Universal AI Skills Ecosystem (UASE)** safely from the project workspace (`.\.venv\Scripts\uase.exe` on Windows).

## Mandatory Safety Rules

1. **Use real CLI/API only:** Run `.\.venv\Scripts\uase.exe --help` or `<subcommand> --help` before invoking unfamiliar commands or flags. Never invent unverified options.
2. **Never execute untrusted external scripts:** Static analysis (`analyze`) and `test run --runner static` never execute code. Keep `SubprocessRunner` (`--runner subprocess --approve-exec`) disabled unless the user explicitly approves a trusted local skill.
3. **Never install Global Skills without explicit user approval:** Default to `--scope project`. Do not pass `--scope global --allow-global` unless explicitly instructed by the user.
4. **Always preview before installing and never auto-overwrite:** Run `uase install preview` first. Only run `uase install apply --apply` after reviewing files and compatibility.
5. **Respect honest status boundaries:**
   - `no_static_findings` (`static_analysis_only`) does **not** mean a skill is runtime-safe.
   - `unverified_draft` or `quality_reviewed` does **not** mean `verified_functional`.
   - Never report any step as complete without observing actual command/test output.

## Lifecycle Decision Tree

1. **Discover resources:** Run `uase discover "<query>" --json` (filter by `--sources`, `--kind`, or `--platform` — unknown platform compatibility stays explicitly flagged rather than silently marked compatible).
2. **Analyze before trusting:** Run `uase analyze <skill-dir> --json` to inspect verified facts, parent-repo vs skill-level license, static security findings, and unverified layers.
3. **Create or improve:**
   - Create: `uase create from-prompt`, `uase create from-repo`, `uase create from-docs`, or `uase create from-workflow` (local paths only).
   - Compare/improve/rollback: `uase edit diff <before-dir> <after-dir>` (read-only), `uase edit optimize <skill-dir>` (snapshots automatically), and `uase edit rollback <snapshot-dir>`.
4. **Test & evaluate (4-tier):** Run `uase test run <skill-dir> --runner static|handoff --html-out <path>`.
5. **Compatibility & safe install:**
   - Check matrix: `uase compatibility matrix <skill-dir>` or `uase compatibility check <skill-dir> --platform antigravity`.
   - Preview: `uase install preview <skill-dir> --platform antigravity --workspace <dir>`.
   - Apply & verify: `uase install apply ... --apply` followed by `uase install verify <target-dir> --platform antigravity`.
6. **Registry & update monitoring:** Manage via `uase registry add|search|tag|archive|export|import|backup|restore` (portable bundles verify `tree_hash` and keep `overwrite=False` default), and check upstream safely via `uase update check|report|history` (read-only; never auto-overwrites).

## References

Read [references/cli-reference.md](references/cli-reference.md) for the verified command signatures and JSON flags supported by `uase`.
