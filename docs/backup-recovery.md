# Backup & Recovery Guide

> **Critical Scope Statement:** A UASE data backup does **not** automatically include external installed Skill targets outside the UASE data directory (`external_targets_included: false`).

## Backup Formats

### Backup v2 (Current)
Created by `SkillsRegistry.backup(dest_zip, include_snapshots=True)` (`uase registry backup`):

- **Portable components:**
  - `registry.db` (required; captured consistently via `sqlite3.Connection.backup()`)
  - `skills/` (versioned registered Skill directories and `_linked/`, excluding `.git`, `node_modules`, `__pycache__`, `.venv`, `.pyc`, `.tmp`, `.lock`, `.DS_Store`, and symlinks)
  - `updates.db` (optional; captured via `sqlite3.Connection.backup()` when present)
- **Machine-local components:**
  - `installs.json` (installation state journal)
  - `backups/edits/` and `backups/installs/` (included when `--snapshots` is enabled, the default)
- **Manifest & Integrity (`uase-backup-manifest.json`):**
  - Records `schema_version: 2`, `uase_version`, `include_snapshots`, `external_targets_included: false`, `portable_components`, `machine_local_components`, `components`, and exact `size` + `sha256` for every archive member.
  - Before publishing, `backup()` verifies all member sizes/SHA-256 digests inside a sibling `.tmp` archive and swaps via `replace_with_retry()` so a failed backup never overwrites an existing valid archive.

### Legacy Backup v1 (Compatibility)
- Archives containing `registry.db` and `skills/` without `uase-backup-manifest.json` are accepted by `restore()` with an explicit warning noting that archive checksums, `updates.db`, `installs.json`, and snapshots are unavailable.

## Restore Validation, Path Rebinding & Recovery Architecture

When `SkillsRegistry.restore(backup_zip)` runs under `storage_operation_lock(data_dir)`:

1. **Pre-mutation validation:** Extracts to isolated staging under `cache_dir`, rejects symlinks, zip-slip/traversal, duplicate or unexpected members, verifies `schema_version`, checks every declared file's size and SHA-256 (rejecting unlisted files), runs `sqlite_integrity_ok()` (`PRAGMA integrity_check`) on `registry.db` and `updates.db`, and validates `installs.json` schema.
2. **Cross-`data_dir` rebinding:** Rebinds `skills.storage_path` in staged `registry.db` to the target `UasePaths.skills_dir` (clearing untrusted external paths).
3. **External revalidation marking:** Sets `external_target_verified: false`, `revalidation_required: true`, and `origin_scope: "restored_machine_local"` on all restored `installs.json` records (and rebinds `backup_path` only when matching snapshot folders exist inside the backup).
4. **Pre-restore recovery checkpoint:** Creates `backups/pre-restore-<timestamp>-<uid>/` with `recovery-manifest.json` containing SHA-256 hashes of every pre-existing component and verifies readability before any live store is touched.
5. **Durable restore journal:** Writes `.uase-restore-journal.json` (`status: "pending"`), then swaps `registry.db`, `skills/`, `updates.db`, `installs.json`, and snapshots step-by-step.
6. **Automatic & fresh-process recovery:**
   - If an exception occurs mid-restore, `restore()` marks the journal `"recovering"`, calls `recover_from_restore_journal()`, validates live SQLite/JSON integrity, and removes the journal only on full recovery.
   - If the process crashes (`os._exit`/power loss) between swaps, the next call to `SkillsRegistry`, `SafeInstaller`, `SkillEditor`, or `UpdateHistoryStore` triggers `recover_interrupted_restore()`, idempotently restoring the pre-restore state from the verified checkpoint.

> **Honest Atomicity Boundary:** Multi-store swaps across SQLite files and directories on Windows/POSIX cannot provide true cross-filesystem OS-level ACID transactions. UASE provides **pre-mutation validation + durable checkpoint/journal recovery** so interrupted restores converge back to the prior verified state instead of leaving silent mixed corruption.

## Manual Recovery When Automatic Recovery Fails

If a recovery artifact itself is corrupted or the journal cannot complete recovery, UASE raises a `RuntimeError` and **preserves** both `.uase-restore-journal.json` and `backups/pre-restore-.../`:

1. Do **not** delete `backups/pre-restore-*` or `.uase-restore-journal.json` until inspection is complete.
2. Inspect `.uase-restore-journal.json` to see `completed_steps`, `recovery_dir`, and `error`.
3. Verify SQLite backups in `recovery_dir` (`sqlite3 registry.db "PRAGMA integrity_check;"`) and compare file hashes against `recovery_dir/recovery-manifest.json`.
4. After manually restoring verified components (or confirming a clean backup zip), remove `.uase-restore-journal.json` before re-opening `SkillsRegistry`.

## External Installation Revalidation

After any `restore()`, `SafeInstaller.get_active_installations()` excludes unverified restored targets, and `uninstall`/`rollback` raise `InstallSecurityError` until `SafeInstaller.revalidate_installation(target_dir, platform_id)` confirms `.uase-install-manifest.json`, `platform_id`, `SKILL.md` frontmatter, and managed file hashes on disk.
