# Troubleshooting

## 1. Accidental `<repo>/data/` Created During Local Runs
- **Cause:** Running stateful CLI commands (`registry`, `install`, `edit optimize/rollback`, `update`) without `--data-dir` or `UASE_DATA_DIR` defaults storage to `<repo_root>/data`.
- **Resolution:** Always pass `--data-dir <isolated-path>` or set `UASE_DATA_DIR` when testing.

## 2. `InstallSecurityError` on `install apply`
- **Global install blocked:** Pass `--scope project` (recommended) or `--scope global --allow-global` with explicit approval.
- **Rule/instruction conversion blocked:** Converting `.mdc`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, or `copilot-instructions.md` requires `--allow-conversion` after reviewing scope changes.
- **Target already exists:** Pass `--conflict backup_and_replace`, `--conflict rename`, or `--allow-overwrite`.
- **Symlink mode unavailable on Windows:** Non-elevated Windows accounts without Developer Mode cannot create directory symlinks (`verify_symlink_support()` returns `False`). Use the default `--mode copy`.

## 3. `InstallSecurityError: ... revalidate_installation()` After Restore
- **Cause:** After `uase registry restore`, external `installs.json` paths are marked `revalidation_required=True` because external targets are machine-local and not included in backups.
- **Resolution:** Inspect the external folder manually, then run `SafeInstaller(paths).revalidate_installation(target_dir, platform_id)` (or verify hashes via `uase install verify <target_dir> --platform <id>`).

## 4. `uase install verify` Fails with `mismatched_files`
- **Cause:** One or more UASE-managed files were modified after installation relative to `managed_file_hashes` in `.uase-install-manifest.json`.
- **Resolution:** Inspect the modified files listed in `mismatched_files`, or restore from an installer backup via `uase install rollback <backup-dir> --data-dir <dir>`.

## 5. Interrupted Restore Recovery Error (`Pre-restore recovery artifact corrupted`)
- **Cause:** `.uase-restore-journal.json` detected an unfinished restore whose recovery snapshot failed checksum verification.
- **Resolution:** Follow manual inspection in [Backup & Recovery](backup-recovery.md#manual-recovery-when-automatic-recovery-fails). Do not delete `backups/pre-restore-*` until verified.

## 6. `uase test run --runner subprocess` Blocked (Exit Code `2`)
- **Cause:** `SubprocessRunner` is disabled by default and also rejects Skills that fail static security scans.
- **Resolution:** Use `--runner static` or `--runner handoff`, or pass `--approve-exec` only for trusted local Skills that pass `uase analyze`.

## 7. `PermissionError` or File Lock Contention on Windows
- **Cause:** Concurrent access or antivirus indexing on temporary files.
- **Resolution:** UASE retries `os.replace` (`replace_with_retry`, 8 attempts on Windows) and uses OS-released `msvcrt` byte locks on `.uase-storage.lock`. If a lock timeout (`30s`) occurs, verify no external process holds open handles in `data_dir`.
