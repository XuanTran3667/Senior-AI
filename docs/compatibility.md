# Platform Compatibility Matrix

`CompatibilityEngine` (`src/uase/modules/compatibility.py`) evaluates Skills and convertible resources against 11 documented platform specifications (`PLATFORM_SPECS`) and pairs with capability-honest adapters in `src/uase/adapters/platforms/__init__.py`.

## Compatibility Levels

1. **`native_supported`:** Valid `SKILL.md` package supported natively by the target platform.
2. **`supported_with_conversion`:** Resource requires conversion (e.g., `.mdc`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `copilot-instructions.md`, workflow YAML/JSON -> `SKILL.md`; or `SKILL.md` folder -> `.skill` archive for `claude_ai`).
3. **`partially_supported`:** Valid `SKILL.md` declaring `allowed-tools` on a platform where `supports_allowed_tools=False`.
4. **`unsupported`:** Non-skill resources (`mcp_server`, `framework_library`, `tool_plugin`), invalid frontmatter, or unrecognized directories without `SKILL.md`.
5. **`unknown`:** Platform ID has no registered specification (`verified_against_docs=False`).

## Documented Platform Specifications

| Platform ID | Project Path | Global Path (Relative to `$HOME`) | Formats | `allowed-tools` | Key Capability / Notes |
|---|---|---|---|---|---|
| `antigravity` | `.agents/skills` | `.gemini/config/skills` | `SKILL.md` | No | Shared Antigravity App & IDE workspace spec; warns if `SKILL.md > 24,000` bytes. |
| `antigravity_app` | `.agents/skills` | `.gemini/config/skills` | `SKILL.md` | No | Antigravity 2.0 Desktop; does NOT read `~/.gemini/antigravity-cli/skills` or legacy `~/.gemini/antigravity/skills`. |
| `antigravity_ide` | `.agents/skills` | `.gemini/config/skills` | `SKILL.md` | No | Antigravity IDE; supports legacy `~/.gemini/antigravity/skills`, not `antigravity-cli/skills`. |
| `antigravity_cli` | `.agents/skills` | `.gemini/config/skills` | `SKILL.md` | No | CLI (`agy`); auto-maps skills to `/<skill-name>` slash commands; warns on CLI-only global paths. |
| `claude_code` | `.claude/skills` | `.claude/skills` | `SKILL.md` | Yes | Native `allowed-tools` support; warns if using Antigravity `resources/` folder convention. |
| `claude_ai` | `None` | `None` | `.skill` zip | No | Uses `ClaudeAiPackageAdapter` (packaging & zip check only; no directory install/uninstall). |
| `cursor` | `.cursor/skills` | `.cursor/skills` | `SKILL.md`, `.mdc` (conversion) | No | `.cursor/rules/*.mdc` conversion triggers `ConversionReviewReport` (`needs_review=True`). |
| `windsurf` | `.windsurf/skills` | `.codeium/windsurf/skills` | `SKILL.md` | No | Cascade Skill folder installation. |
| `vscode_copilot` | `.github/skills` | `.copilot/skills` | `SKILL.md`, `.github/copilot-instructions.md` (conversion) | No | Platform detection checks `.github/skills` or `.github/copilot-instructions.md` (not bare `.github/`). |
| `gemini_cli` | `.gemini/skills` | `.gemini/skills` | `SKILL.md` | No | Workspace `.gemini/skills` / `.agents/skills` > user `.gemini/skills`. |
| `agentskills_generic` | `.agents/skills` | `.agents/skills` | `SKILL.md` | No | Generic `agentskills.io` folder specification. |

## Conversion Review & Capability Honesty

- **Rule/Instruction Conversion:** Converting always-on instructions (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `copilot-instructions.md`) or Cursor `.mdc` rules (`alwaysApply`, `globs`) to on-demand `SKILL.md` changes activation semantics. `CompatibilityEngine` populates `ConversionReviewReport(needs_review=True)` and `SafeInstaller` blocks installation unless `--allow-conversion` / `allow_scope_changing_conversion=True` is passed.
- **Platform Differences:** `ClaudeAiPackageAdapter` does not expose `resolve_install_target` or `uninstall` because Claude.ai has no local directory installation path. Unknown compatibility is never promoted to `native_supported` or `compatible`.
