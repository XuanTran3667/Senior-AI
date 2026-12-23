# Security Model

UASE applies a **Zero-Trust** model to untrusted Skills, repositories, bundles, and upstream updates.

## 1. Untrusted Input & Static Scanning (`src/uase/security/scanner.py`)

- External Skills, repositories, and archives are never executed during discovery, analysis, creation, editing, registration, update checking, or installation.
- `scan_skill_directory()` scans text files (`.md`, `.txt`, `.py`, `.sh`, `.bash`, `.ps1`, `.bat`, `.cmd`, `.js`, `.mjs`, `.ts`, `.json`, `.yaml`, `.yml`, `.toml`) while skipping symlinks and build/venv folders:
  - **Secrets (`SEC-SECRET-001..003`):** SSH keys/credential paths, hardcoded token prefixes (`sk-`, `ghp_`, `AKIA`, `AIza`), secret env-var lookups.
  - **Exfiltration (`SEC-EXFIL-001..002`):** Outbound HTTP POST/upload patterns and known capture/tunneling domains.
  - **Dangerous Commands (`SEC-CMD-001..003`):** Destructive `rm -rf`/`Remove-Item`, pipe-to-shell/encoded PowerShell, `eval`/`exec`/`os.system`.
  - **Prompt Injection (`SEC-INJ-001`):** Instruction-override phrases (e.g., `ignore previous instructions`, `do not tell the user`).
  - **Hidden Unicode (`SEC-UNI-001`):** Zero-width and bidirectional override characters.
  - **Unsafe YAML/Frontmatter (`SEC-YAML-001` & `frontmatter.py`):** Executable `---js`/`---javascript`/`---coffee`/`---python` tags and `!!python/object`.
  - **Symlinks & Broad Permissions (`SEC-PATH-001`, `SEC-PERM-001`):** Symlinks/junctions inside skill trees and wildcard `allowed-tools`.
- Static scans pass only when `risk_level` is `no_static_findings` or `low`. Critical findings always dominate lower-severity findings (`SEVERITY_RANK`).
- **Secret Redaction:** `ModelEndpointGenerationProvider._redact_secret()` strips API keys, Bearer tokens, and query-string `key`/`token`/`api_key` values from error warnings before fallback.

## 2. Path, Symlink & Archive Guards (`src/uase/security/path_guard.py`)

- `ensure_within_base(base_dir, target_path)` resolves both paths, normalizes Windows `\\?\` extended-length prefixes, and raises `PathSafetyError` if `target_path` escapes `base_dir`.
- `validate_archive_member()` rejects null bytes, absolute/POSIX/Windows drive paths, and `..` traversal.
- `registry.py` and `installer.py` reject zip symlink entries (`stat.S_ISLNK`) and skip host symlinks during tree copies and removals (`safe_rmtree_no_follow`).

## 3. License Verification (`src/uase/security/license_check.py`)

- Separates `skill_declared` (`SKILL.md` frontmatter or skill-level `LICENSE`) from `parent_repo_inherited` (parent repository `LICENSE`/`package.json`).
- Flags `conflict` scope when skill and parent-repo licenses disagree, and never auto-promotes a parent repo license as a standalone skill-level SPDX declaration.

## 4. Approval Gates & Operational Controls

- **Registry (`registry.py`):** `register_skill_dir()` blocks static security findings (`--allow-flagged` overrides) and rejects `NATIVE_SKILL` directories with missing `SKILL.md` or invalid frontmatter. `import_skill_bundle()` checks zip-slip, duplicate skill ID (`--overwrite` overrides), `tree_hash` (`--allow-hash-mismatch` overrides), and static security scan (`--allow-flagged` overrides). `export_skill_bundle()` strips `storage_path` and local path values from `source`/`source_url`.
- **Installer (`installer.py`):** Defaults to `dry_run=True`; blocks `--scope global` unless `--allow-global`; blocks rule/instruction scope changes unless `--allow-conversion`; enforces conflict policies (`abort`, `backup_and_replace`, `rename`); verifies `.uase-install-manifest.json`, `platform_id`, and SHA-256 `managed_file_hashes` via `verify_installation()`.
- **External Target Revalidation:** Restored `installs.json` records are marked `revalidation_required=True` and `external_target_verified=False`. Destructive actions (`uninstall`, `rollback`) are blocked until `revalidate_installation()` verifies the live target manifest and hashes.
- **Subprocess Runner (`runners/__init__.py` & `cli.py`):** `SubprocessRunner` is disabled by default; requires `--approve-exec` (`explicit_approval=True`) AND clean static scan, uses a stripped environment without API keys/tokens, and is **not** an OS/kernel sandbox.
- **Restore Recovery Gate (`storage.py`):** Every store (`SkillsRegistry`, `SafeInstaller`, `SkillEditor`, `UpdateHistoryStore`) checks `.uase-restore-journal.json` on startup and inside operations under `storage_operation_lock`.

## 5. Limitations of Static Scanning

Static regex scanning (`scan_scope="static_analysis_only"`) **cannot guarantee runtime safety**. Obfuscated payloads, dynamic runtime downloads, logic bugs, and supply-chain behavior in external packages remain untested (`untested_layers`: `runtime_script_execution`, `live_network_behavior`, `llm_behavioral_eval`, `supply_chain_dependencies`). Passing static checks never implies runtime safety.
