"""Module 6 (D3.3) — Safe, Dry-Run-First, Cross-Platform Skills Installer."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
import yaml

from uase.adapters.platforms import (
    ClaudeAiPackageAdapter,
    DirectoryPlatformAdapter,
    InstallPreview,
    VerificationResult,
    get_platform_adapter,
)
from uase.core.config import UasePaths
from uase.core.frontmatter import FRONTMATTER_PATTERN, parse_and_validate_frontmatter
from uase.core.hashing import compute_tree_hash_v2, sha256_bytes
from uase.core.models import utc_now_iso
from uase.core.storage import (
    atomic_write_text as _shared_atomic_write_text,
    file_lock,
    recover_interrupted_restore,
    replace_with_retry,
    safe_copy_tree as _safe_copy_tree,
    safe_rmtree_no_follow,
    storage_operation_lock,
)
from uase.modules.compatibility import CompatibilityLevel
from uase.security.path_guard import PathSafetyError, detect_symlinks, ensure_within_base
from uase.security.scanner import scan_skill_directory


class InstallSecurityError(PermissionError):
    """Raised when SafeInstaller blocks an unsafe, unapproved, or conflicting operation."""


class InstallStateError(RuntimeError):
    """Raised when installs.json is corrupted or installation state completion fails."""


class InstallResult(BaseModel):
    """Structured outcome of an install, preview, uninstall, or rollback action."""

    action: str  # preview | install | package | uninstall | rollback
    dry_run: bool
    platform_id: str
    skill_name: str
    scope: str
    mode: str = "copy"
    target_path: str
    backup_path: str | None = None
    compatibility_level: CompatibilityLevel
    preview: InstallPreview | None = None
    verification: VerificationResult | None = None
    preserved_unmanaged_files: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def verify_symlink_support() -> bool:
    """Safely probe whether the current OS user can create directory symlinks in a temp folder."""
    try:
        with tempfile.TemporaryDirectory(prefix="uase_sym_") as tmp:
            root = Path(tmp)
            src = root / "src"
            dst = root / "dst"
            src.mkdir()
            os.symlink(src, dst, target_is_directory=True)
            return dst.is_symlink()
    except (OSError, NotImplementedError):
        return False


def _atomic_write_text(dest: Path, text: str) -> None:
    _shared_atomic_write_text(dest, text)


def _replace_with_windows_retry(src: Path, dest: Path) -> None:
    replace_with_retry(src, dest)


def _rename_staged_skill(staged_dir: Path, new_name: str) -> Path:
    """Rename staged skill dir and update SKILL.md frontmatter `name` while preserving content."""
    skill_md = staged_dir / "SKILL.md"
    if skill_md.is_file():
        raw = skill_md.read_text(encoding="utf-8", errors="replace")
        match = FRONTMATTER_PATTERN.match(raw)
        if match:
            parsed = yaml.safe_load(match.group(2))
            if isinstance(parsed, dict):
                updated = dict(parsed)
                updated["name"] = new_name
                yaml_block = yaml.safe_dump(updated, sort_keys=False, allow_unicode=True).rstrip("\r\n")
                if "\r\n" in raw:
                    yaml_block = yaml_block.replace("\r\n", "\n").replace("\n", "\r\n")
                rebuilt = raw[: match.start(2)] + yaml_block + raw[match.end(2) :]
                skill_md.write_text(rebuilt, encoding="utf-8")

    renamed_dir = staged_dir.with_name(new_name)
    if renamed_dir != staged_dir:
        _replace_with_windows_retry(staged_dir, renamed_dir)
    return renamed_dir


class SafeInstaller:
    """Zero-Trust Skills Installer enforcing dry-run default, backups, verification, and rollback."""

    def __init__(self, paths: UasePaths | None = None) -> None:
        self.paths = paths or UasePaths.resolve()
        self.paths.ensure_dirs()
        self._ensure_restore_recovered()

    def _ensure_restore_recovered(self) -> bool:
        return recover_interrupted_restore(
            data_dir=self.paths.data_dir,
            backups_dir=self.paths.backups_dir,
            db_path=self.paths.db_path,
            skills_dir=self.paths.skills_dir,
        )

    def _backup_existing_target(
        self, target_dir: Path, platform_id: str, skill_name: str, label: str = ""
    ) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        short_id = uuid.uuid4().hex[:6]
        leaf = f"{label}-{stamp}-{short_id}" if label else f"{stamp}-{short_id}"
        snap_root = ensure_within_base(
            self.paths.backups_dir,
            self.paths.backups_dir / "installs" / platform_id / skill_name / leaf,
        )
        content_dir = snap_root / "skill"
        _safe_copy_tree(target_dir, content_dir)
        manifest = {
            "target_path": str(target_dir.resolve()),
            "platform_id": platform_id,
            "skill_name": skill_name,
            "existed": True,
            "tree_hash_v2": compute_tree_hash_v2(content_dir),
            "created_at": utc_now_iso(),
        }
        _atomic_write_text(snap_root / "install-backup.json", json.dumps(manifest, indent=2))
        return snap_root

    def _record_nonexistent_backup(self, target_dir: Path, platform_id: str, skill_name: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        short_id = uuid.uuid4().hex[:6]
        snap_root = ensure_within_base(
            self.paths.backups_dir,
            self.paths.backups_dir / "installs" / platform_id / skill_name / f"{stamp}-{short_id}",
        )
        snap_root.mkdir(parents=True, exist_ok=True)
        manifest = {
            "target_path": str(target_dir.resolve()),
            "platform_id": platform_id,
            "skill_name": skill_name,
            "existed": False,
            "created_at": utc_now_iso(),
        }
        _atomic_write_text(snap_root / "install-backup.json", json.dumps(manifest, indent=2))
        return snap_root

    @property
    def _state_file(self) -> Path:
        return self.paths.data_dir / "installs.json"

    @property
    def _state_lock_file(self) -> Path:
        return self.paths.data_dir / "installs.json.lock"

    def _load_install_records_unlocked(self) -> list[dict[str, Any]]:
        state_file = self._state_file
        if not state_file.is_file():
            return []
        raw_text = state_file.read_text(encoding="utf-8", errors="replace")
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            corrupt_copy = self._preserve_corrupt_state_file(state_file)
            raise InstallStateError(
                f"Corrupted installation state JSON at {state_file}; "
                f"preserved corrupt file at {corrupt_copy}: {exc}"
            ) from exc

        if not isinstance(parsed, list) or any(not isinstance(item, dict) for item in parsed):
            corrupt_copy = self._preserve_corrupt_state_file(state_file)
            raise InstallStateError(
                f"Invalid installation state format at {state_file} (expected JSON array of objects); "
                f"preserved file at {corrupt_copy}."
            )
        return list(parsed)

    @staticmethod
    def _preserve_corrupt_state_file(state_file: Path) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        corrupt_copy = state_file.with_name(f"{state_file.name}.corrupt-{stamp}-{uuid.uuid4().hex[:6]}")
        shutil.copy2(state_file, corrupt_copy)
        return corrupt_copy

    def _begin_install_operation(
        self,
        *,
        action: str,
        platform_id: str,
        skill_name: str,
        scope: str,
        target_path: Path,
        backup_path: Path | None,
        mode: str = "copy",
        tree_hash_v2: str | None = None,
    ) -> str:
        op_id = uuid.uuid4().hex[:12]
        entry: dict[str, Any] = {
            "operation_id": op_id,
            "timestamp": utc_now_iso(),
            "action": action,
            "platform_id": platform_id,
            "skill_name": skill_name,
            "scope": scope,
            "mode": mode,
            "target_path": str(target_path.resolve()),
            "backup_path": str(backup_path.resolve()) if backup_path else None,
            "tree_hash_v2": tree_hash_v2,
            "status": "pending",
            "verified": None,
        }
        with file_lock(self._state_lock_file):
            records = self._load_install_records_unlocked()
            records.append(entry)
            _atomic_write_text(self._state_file, json.dumps(records, indent=2))
        return op_id

    def _finalize_install_operation(
        self,
        op_id: str,
        *,
        status: str,
        verified: bool | None,
        tree_hash_v2: str | None = None,
        error: str | None = None,
        notes: list[str] | None = None,
    ) -> None:
        try:
            with file_lock(self._state_lock_file):
                records = self._load_install_records_unlocked()
                matched = False
                for rec in reversed(records):
                    if rec.get("operation_id") == op_id:
                        rec["status"] = status
                        rec["verified"] = verified
                        rec["completed_at"] = utc_now_iso()
                        if tree_hash_v2 is not None or status in {"completed", "failed"}:
                            rec["tree_hash_v2"] = tree_hash_v2
                        if error is not None:
                            rec["error"] = error
                        if notes:
                            rec["notes"] = notes
                        matched = True
                        break
                if not matched:
                    raise InstallStateError(f"Pending installation operation '{op_id}' missing from {self._state_file}.")
                _atomic_write_text(self._state_file, json.dumps(records, indent=2))
        except Exception as exc:
            if isinstance(exc, InstallStateError):
                raise
            raise InstallStateError(
                f"Filesystem operation finished but failed to finalize installation journal for operation '{op_id}': {exc}"
            ) from exc

    def _record_install_state(self, result: InstallResult) -> None:
        with file_lock(self._state_lock_file):
            records = self._load_install_records_unlocked()
            records.append({
                "operation_id": uuid.uuid4().hex[:12],
                "timestamp": utc_now_iso(),
                "action": result.action,
                "platform_id": result.platform_id,
                "skill_name": result.skill_name,
                "scope": result.scope,
                "mode": result.mode,
                "target_path": str(Path(result.target_path).resolve()),
                "backup_path": result.backup_path,
                "tree_hash_v2": result.verification.tree_hash_v2 if result.verification else None,
                "status": "completed",
                "verified": result.verification.verified if result.verification else None,
            })
            _atomic_write_text(self._state_file, json.dumps(records, indent=2))

    def get_install_history(self) -> list[dict[str, Any]]:
        """Read installation journal records safely under storage and file locks."""
        with storage_operation_lock(self.paths.data_dir):
            self._ensure_restore_recovered()
            with file_lock(self._state_lock_file):
                return self._load_install_records_unlocked()

    def _latest_target_record(
        self, platform_id: str, target_path: Path, records: list[dict[str, Any]] | None = None
    ) -> dict[str, Any] | None:
        canonical = str(target_path.resolve())
        rows = records if records is not None else self.get_install_history()
        for rec in reversed(rows):
            rec_plat = str(rec.get("platform_id") or "")
            raw_t = str(rec.get("target_path") or "")
            if not rec_plat or not raw_t:
                continue
            if rec_plat == platform_id and str(Path(raw_t).resolve()) == canonical:
                return rec
        return None

    def get_unverified_installations(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Return restored or unverified external installation records requiring explicit revalidation."""
        unverified: dict[tuple[str, str], dict[str, Any]] = {}
        for rec in self.get_install_history():
            status = rec.get("status", "completed")
            if status != "completed":
                continue
            platform_id = str(rec.get("platform_id") or "")
            raw_target = str(rec.get("target_path") or "")
            if not platform_id or not raw_target:
                continue
            key = (platform_id, str(Path(raw_target).resolve()))
            if rec.get("revalidation_required") or rec.get("external_target_verified") is False:
                unverified[key] = rec
            else:
                unverified.pop(key, None)
        return unverified

    def get_active_installations(self, *, include_unverified: bool = False) -> dict[tuple[str, str], dict[str, Any]]:
        """Derive current verified active installations from completed journal records."""
        active: dict[tuple[str, str], dict[str, Any]] = {}
        for rec in self.get_install_history():
            status = rec.get("status", "completed")
            if status != "completed":
                continue
            platform_id = str(rec.get("platform_id") or "")
            raw_target = str(rec.get("target_path") or "")
            if not platform_id or not raw_target:
                continue
            key = (platform_id, str(Path(raw_target).resolve()))
            if not include_unverified and (
                rec.get("revalidation_required") or rec.get("external_target_verified") is False
            ):
                active.pop(key, None)
                continue
            action = rec.get("action")
            if action in {"install", "package", "revalidate"}:
                active[key] = rec
            elif action == "uninstall":
                active.pop(key, None)
            elif action == "rollback":
                if rec.get("tree_hash_v2"):
                    active[key] = rec
                else:
                    active.pop(key, None)
        return active

    def _verify_external_target_contract(
        self,
        target: Path,
        platform_id: str,
        *,
        require_journal_verified: bool = True,
    ) -> dict[str, Any]:
        """Verify target directory, UASE manifest, platform, skill identity, and managed file hashes."""
        if not target.exists() and not target.is_symlink():
            raise FileNotFoundError(f"Target not found: {target}")

        latest_rec = self._latest_target_record(platform_id, target)
        if require_journal_verified and latest_rec is not None:
            if latest_rec.get("revalidation_required") or latest_rec.get("external_target_verified") is False:
                raise InstallSecurityError(
                    f"Installation record for '{target}' ({platform_id}) was restored from backup or marked unverified; "
                    "run revalidate_installation() explicitly before destructive operations."
                )

        if target.is_symlink():
            linked_root = ensure_within_base(self.paths.skills_dir, self.paths.skills_dir / "_linked")
            try:
                resolved_target = ensure_within_base(linked_root, target.resolve())
            except PathSafetyError as exc:
                raise InstallSecurityError(
                    f"Symlink target '{target}' resolves outside UASE linked storage '{linked_root}'."
                ) from exc
            skill_md = resolved_target / "SKILL.md"
            if not skill_md.is_file():
                raise InstallSecurityError(f"Symlink target '{resolved_target}' is missing SKILL.md.")
            fm = parse_and_validate_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            if not fm.valid or str(fm.data.get("name") or "").strip() != target.name:
                raise InstallSecurityError(
                    f"Symlink skill identity mismatch at '{target}' (frontmatter name={fm.data.get('name')!r})."
                )
            return {
                "mode": "symlink",
                "skill_name": target.name,
                "managed_files": set(),
                "tree_hash_v2": compute_tree_hash_v2(resolved_target),
                "manifest_file": None,
            }

        manifest_file = target / ".uase-install-manifest.json"
        if not manifest_file.is_file():
            raise InstallSecurityError(
                f"Refusing operation on unmanaged directory without .uase-install-manifest.json: {target}"
            )
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise InstallSecurityError(f"Corrupted install manifest JSON at {manifest_file}: {exc}") from exc
        if not isinstance(manifest, dict) or manifest.get("managed_by") != "uase":
            raise InstallSecurityError(f"Invalid or non-UASE install manifest at {manifest_file}.")

        manifest_platform = str(manifest.get("platform_id") or "")
        if manifest_platform != platform_id:
            raise InstallSecurityError(
                f"Target platform mismatch: manifest declares '{manifest_platform}', expected '{platform_id}'."
            )

        skill_name = str(manifest.get("skill_name") or "").strip()
        if not skill_name or skill_name != target.name:
            raise InstallSecurityError(
                f"Target skill identity mismatch: manifest declares '{skill_name}', directory is '{target.name}'."
            )

        skill_md = target / "SKILL.md"
        if skill_md.is_file():
            fm = parse_and_validate_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            declared_name = str(fm.data.get("name") or "").strip()
            if not fm.valid or declared_name != skill_name:
                raise InstallSecurityError(
                    f"SKILL.md frontmatter name '{declared_name}' mismatches expected skill '{skill_name}'."
                )

        raw_managed = manifest.get("managed_files", [])
        if not isinstance(raw_managed, list):
            raise InstallSecurityError(f"Invalid managed_files list in {manifest_file}.")
        managed_files = {str(rel) for rel in raw_managed}
        for rel in sorted(managed_files):
            candidate = ensure_within_base(target, target / rel)
            if not candidate.is_file():
                raise InstallSecurityError(f"Target missing declared managed file: {rel}")

        raw_hashes = manifest.get("managed_file_hashes")
        if isinstance(raw_hashes, dict):
            for rel, expected_sha in raw_hashes.items():
                candidate = ensure_within_base(target, target / str(rel))
                if not candidate.is_file():
                    raise InstallSecurityError(f"Target missing hashed managed file: {rel}")
                actual_sha = sha256_bytes(candidate.read_bytes())
                if actual_sha != expected_sha:
                    raise InstallSecurityError(
                        f"Target content hash mismatch for '{rel}': expected {expected_sha}, got {actual_sha}."
                    )

        current_tree_hash = compute_tree_hash_v2(target)
        if not require_journal_verified and latest_rec is not None and latest_rec.get("tree_hash_v2"):
            # During explicit revalidation when manifest lacks per-file hashes, enforce full tree hash
            if not isinstance(raw_hashes, dict) and current_tree_hash != latest_rec["tree_hash_v2"]:
                raise InstallSecurityError(
                    f"Target tree_hash_v2 mismatch: recorded {latest_rec['tree_hash_v2']}, actual {current_tree_hash}."
                )

        return {
            "mode": "copy",
            "skill_name": skill_name,
            "managed_files": managed_files,
            "tree_hash_v2": current_tree_hash,
            "manifest_file": manifest_file,
        }

    def revalidate_installation(self, target_dir: Path, platform_id: str) -> VerificationResult:
        """Explicitly revalidate an external installation target without modifying target files."""
        target = target_dir.resolve()
        with storage_operation_lock(self.paths.data_dir):
            self._ensure_restore_recovered()
            try:
                checked = self._verify_external_target_contract(
                    target, platform_id, require_journal_verified=False
                )
            except Exception as exc:
                return VerificationResult(
                    verified=False,
                    platform_id=platform_id,
                    target_path=str(target),
                    details=f"Revalidation failed: {exc}",
                )

            with file_lock(self._state_lock_file):
                records = self._load_install_records_unlocked()
                canonical = str(target)
                for rec in records:
                    if (
                        str(rec.get("platform_id") or "") == platform_id
                        and rec.get("target_path")
                        and str(Path(str(rec["target_path"])).resolve()) == canonical
                        and rec.get("revalidation_required")
                    ):
                        rec["revalidation_required"] = False
                        rec["external_target_verified"] = True
                records.append({
                    "operation_id": uuid.uuid4().hex[:12],
                    "timestamp": utc_now_iso(),
                    "action": "revalidate",
                    "platform_id": platform_id,
                    "skill_name": checked["skill_name"],
                    "scope": "project",
                    "mode": checked["mode"],
                    "target_path": canonical,
                    "backup_path": None,
                    "tree_hash_v2": checked["tree_hash_v2"],
                    "status": "completed",
                    "verified": True,
                    "external_target_verified": True,
                    "revalidation_required": False,
                })
                _atomic_write_text(self._state_file, json.dumps(records, indent=2))

            return VerificationResult(
                verified=True,
                platform_id=platform_id,
                target_path=str(target),
                tree_hash_v2=checked["tree_hash_v2"],
                details="Explicitly revalidated external installation target, manifest, and content hashes.",
            )

    def install(
        self,
        source_path: Path,
        platform_id: str,
        scope: str = "project",
        workspace: Path | None = None,
        home_dir: Path | None = None,
        output_dir: Path | None = None,
        dry_run: bool = True,
        allow_global: bool = False,
        allow_overwrite: bool = False,
        conflict_policy: str = "abort",  # abort | backup_and_replace | rename
        mode: str = "copy",  # copy (default on Windows) | symlink
        allow_flagged: bool = False,
        allow_scope_changing_conversion: bool = False,
    ) -> InstallResult:
        """Preview or safely install/package a Skill onto a target platform."""
        src = source_path.resolve()
        if not src.exists():
            raise FileNotFoundError(f"Source path not found: {src}")

        if src.is_dir():
            if detect_symlinks(src):
                raise InstallSecurityError(f"Blocked source containing symlinks: {src}")
            sec = scan_skill_directory(src)
            if not sec.passed and not allow_flagged:
                raise InstallSecurityError(
                    f"Blocked installation due to static security findings ({sec.risk_level})."
                )

        adapter = get_platform_adapter(platform_id)
        assessment = adapter.validate_compatibility(src)
        if assessment.level in {CompatibilityLevel.UNSUPPORTED, CompatibilityLevel.UNKNOWN}:
            raise InstallSecurityError(
                f"Platform '{platform_id}' is {assessment.level.value}: {'; '.join(assessment.reasons)}"
            )

        if isinstance(adapter, ClaudeAiPackageAdapter):
            pkg_out = (output_dir or (self.paths.cache_dir / "packages")).resolve()
            preview = adapter.preview_install(src, pkg_out)
            if dry_run:
                return InstallResult(
                    action="preview",
                    dry_run=True,
                    platform_id=platform_id,
                    skill_name=preview.skill_name,
                    scope="package",
                    target_path=preview.target_path,
                    compatibility_level=assessment.level,
                    preview=preview,
                    notes=["Dry-run enabled; no .skill package written."],
                )
            if preview.would_overwrite_existing and not allow_overwrite:
                raise InstallSecurityError(
                    f"Package already exists at {preview.target_path}; pass allow_overwrite=True to replace."
                )
            with storage_operation_lock(self.paths.data_dir):
                self._ensure_restore_recovered()
                pkg_target = Path(preview.target_path).resolve()
                op_id = self._begin_install_operation(
                    action="package",
                    platform_id=platform_id,
                    skill_name=preview.skill_name,
                    scope="package",
                    target_path=pkg_target,
                    backup_path=None,
                    mode="package",
                )
                try:
                    pkg_path = adapter.transform_skill(src, pkg_out)
                    ver = adapter.verify_installation(pkg_path)
                except Exception as exc:
                    try:
                        self._finalize_install_operation(op_id, status="failed", verified=False, error=str(exc))
                    except InstallStateError:
                        pass
                    raise
                self._finalize_install_operation(
                    op_id,
                    status="completed",
                    verified=ver.verified,
                    tree_hash_v2=compute_tree_hash_v2(src) if src.is_dir() else None,
                )
                return InstallResult(
                    action="package",
                    dry_run=False,
                    platform_id=platform_id,
                    skill_name=preview.skill_name,
                    scope="package",
                    target_path=str(pkg_path),
                    compatibility_level=assessment.level,
                    preview=preview,
                    verification=ver,
                )

        assert isinstance(adapter, DirectoryPlatformAdapter)
        if scope == "global" and not allow_global:
            raise InstallSecurityError(
                "Global installation is blocked by default; pass allow_global=True explicitly."
            )

        if mode == "symlink" and not verify_symlink_support():
            raise InstallSecurityError(
                "Symlink mode requested but OS/user privileges do not permit directory symlinks; use mode='copy'."
            )
        if mode not in {"copy", "symlink"}:
            raise ValueError(f"Unsupported install mode '{mode}': expected 'copy' or 'symlink'.")

        with tempfile.TemporaryDirectory(prefix="uase_stage_") as stage_tmp:
            staged_dir = adapter.transform_skill(src, Path(stage_tmp))
            # Scan transformed staged folder before copying to target
            staged_sec = scan_skill_directory(staged_dir)
            if not staged_sec.passed and not allow_flagged:
                raise InstallSecurityError(
                    f"Transformed skill failed static security scan ({staged_sec.risk_level})."
                )

            skill_name = staged_dir.name
            target_dir = adapter.resolve_install_target(
                skill_name, scope=scope, workspace=workspace, home_dir=home_dir
            )

            if target_dir.exists() and conflict_policy == "rename":
                suffix = 2
                parent = target_dir.parent
                while (parent / f"{skill_name}-{suffix}").exists():
                    suffix += 1
                skill_name = f"{skill_name}-{suffix}"
                target_dir = ensure_within_base(parent, parent / skill_name)
                staged_dir = _rename_staged_skill(staged_dir, skill_name)

            preview = adapter.preview_install(staged_dir, target_dir, scope=scope, assessment=assessment)
            if dry_run:
                notes = ["Dry-run mode (default): no filesystem changes performed."]
                if assessment.conversion_review and assessment.conversion_review.needs_review:
                    notes.append(
                        f"CONVERSION REVIEW REQUIRED ({assessment.conversion_review.source_classification} -> skill): "
                        + " | ".join(assessment.conversion_review.scope_changes)
                    )
                return InstallResult(
                    action="preview",
                    dry_run=True,
                    platform_id=platform_id,
                    skill_name=skill_name,
                    scope=scope,
                    mode=mode,
                    target_path=str(target_dir),
                    compatibility_level=assessment.level,
                    preview=preview,
                    notes=notes,
                )

            if (
                assessment.conversion_review
                and assessment.conversion_review.needs_review
                and not allow_scope_changing_conversion
            ):
                raise InstallSecurityError(
                    f"Automatic conversion of {assessment.conversion_review.source_classification} "
                    f"requires explicit review (needs_review=True): "
                    f"{'; '.join(assessment.conversion_review.scope_changes)}. "
                    "Pass allow_scope_changing_conversion=True after reviewing."
                )

            if target_dir.exists() and not allow_overwrite and conflict_policy != "backup_and_replace":
                raise InstallSecurityError(
                    f"Target skill already exists at {target_dir}. "
                    "Pass allow_overwrite=True or conflict_policy='backup_and_replace'|'rename'."
                )

            with storage_operation_lock(self.paths.data_dir):
                self._ensure_restore_recovered()
                if target_dir.exists() or target_dir.is_symlink():
                    if target_dir.is_symlink():
                        backup_path = self._record_nonexistent_backup(target_dir, platform_id, skill_name)
                    else:
                        backup_path = self._backup_existing_target(target_dir, platform_id, skill_name)
                else:
                    backup_path = self._record_nonexistent_backup(target_dir, platform_id, skill_name)

                op_id = self._begin_install_operation(
                    action="install",
                    platform_id=platform_id,
                    skill_name=skill_name,
                    scope=scope,
                    target_path=target_dir,
                    backup_path=backup_path,
                    mode=mode,
                )

                target_dir.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if mode == "symlink":
                        linked_parent = ensure_within_base(
                            self.paths.skills_dir,
                            self.paths.skills_dir / "_linked" / platform_id,
                        )
                        linked_parent.mkdir(parents=True, exist_ok=True)
                        persisted_src = ensure_within_base(linked_parent, linked_parent / skill_name)
                        temp_backing = ensure_within_base(
                            linked_parent,
                            linked_parent / f".{skill_name}.{uuid.uuid4().hex[:6]}.staging",
                        )
                        displaced_backing: Path | None = None
                        try:
                            _safe_copy_tree(staged_dir, temp_backing)
                            if persisted_src.exists() or persisted_src.is_symlink():
                                displaced_backing = ensure_within_base(
                                    linked_parent,
                                    linked_parent / f".{skill_name}.{uuid.uuid4().hex[:6]}.old",
                                )
                                _replace_with_windows_retry(persisted_src, displaced_backing)
                            _replace_with_windows_retry(temp_backing, persisted_src)
                            if displaced_backing and (displaced_backing.exists() or displaced_backing.is_symlink()):
                                safe_rmtree_no_follow(displaced_backing)
                        except Exception:
                            if displaced_backing and (displaced_backing.exists() or displaced_backing.is_symlink()) and not persisted_src.exists():
                                try:
                                    _replace_with_windows_retry(displaced_backing, persisted_src)
                                except OSError:
                                    pass
                            if temp_backing.exists() or temp_backing.is_symlink():
                                safe_rmtree_no_follow(temp_backing)
                            raise

                        temp_link = target_dir.parent / f".{skill_name}.{uuid.uuid4().hex[:6]}.symlink_staging"
                        displaced_old: Path | None = None
                        try:
                            try:
                                os.symlink(persisted_src, temp_link, target_is_directory=True)
                            except (OSError, NotImplementedError) as sym_exc:
                                raise InstallSecurityError(
                                    f"Failed to create symlink for '{skill_name}': {sym_exc}"
                                ) from sym_exc
                            if not temp_link.is_symlink() or not (temp_link / "SKILL.md").is_file():
                                raise InstallSecurityError("Created symlink target failed SKILL.md validation.")
                            if target_dir.exists() or target_dir.is_symlink():
                                displaced_old = target_dir.parent / f".{skill_name}.{uuid.uuid4().hex[:6]}.old"
                                _replace_with_windows_retry(target_dir, displaced_old)
                            _replace_with_windows_retry(temp_link, target_dir)
                            if not target_dir.is_symlink():
                                raise InstallSecurityError("Installed target is not a valid symlink after swap.")
                            if displaced_old and (displaced_old.exists() or displaced_old.is_symlink()):
                                safe_rmtree_no_follow(displaced_old)
                        except Exception:
                            if temp_link.is_symlink():
                                temp_link.unlink()
                            elif temp_link.exists():
                                safe_rmtree_no_follow(temp_link)
                            if displaced_old and (displaced_old.exists() or displaced_old.is_symlink()) and not (target_dir.exists() or target_dir.is_symlink()):
                                try:
                                    _replace_with_windows_retry(displaced_old, target_dir)
                                except OSError:
                                    pass
                            raise

                        verification = VerificationResult(
                            verified=target_dir.is_symlink() and (target_dir / "SKILL.md").is_file(),
                            platform_id=platform_id,
                            target_path=str(target_dir),
                            tree_hash_v2=compute_tree_hash_v2(persisted_src),
                            details="Verified symlink target contains SKILL.md.",
                        )
                    else:
                        # Atomic staging inside target parent, then swap with automatic recovery
                        temp_target = target_dir.parent / f".{skill_name}.{uuid.uuid4().hex[:6]}.staging"
                        displaced_old = None
                        try:
                            _safe_copy_tree(staged_dir, temp_target)
                            managed_files = sorted(
                                p.relative_to(temp_target).as_posix()
                                for p in temp_target.rglob("*")
                                if p.is_file()
                            )
                            managed_file_hashes = {
                                rel: sha256_bytes((temp_target / rel).read_bytes())
                                for rel in managed_files
                            }
                            manifest = {
                                "managed_by": "uase",
                                "platform_id": platform_id,
                                "skill_name": skill_name,
                                "installed_at": utc_now_iso(),
                                "managed_files": managed_files,
                                "managed_file_hashes": managed_file_hashes,
                            }
                            _atomic_write_text(
                                temp_target / ".uase-install-manifest.json",
                                json.dumps(manifest, indent=2),
                            )
                            if target_dir.exists():
                                displaced_old = target_dir.parent / f".{skill_name}.{uuid.uuid4().hex[:6]}.old"
                                _replace_with_windows_retry(target_dir, displaced_old)
                            _replace_with_windows_retry(temp_target, target_dir)
                            if displaced_old and displaced_old.exists():
                                safe_rmtree_no_follow(displaced_old)
                        except Exception:
                            if displaced_old and displaced_old.exists() and not target_dir.exists():
                                try:
                                    os.replace(displaced_old, target_dir)
                                except OSError:
                                    pass
                            if temp_target.exists():
                                safe_rmtree_no_follow(temp_target)
                            raise
                        verification = adapter.verify_installation(target_dir)
                except Exception as exc:
                    try:
                        self._finalize_install_operation(op_id, status="failed", verified=False, error=str(exc))
                    except InstallStateError:
                        pass
                    raise

                self._finalize_install_operation(
                    op_id,
                    status="completed",
                    verified=verification.verified,
                    tree_hash_v2=verification.tree_hash_v2,
                )
                return InstallResult(
                    action="install",
                    dry_run=False,
                    platform_id=platform_id,
                    skill_name=skill_name,
                    scope=scope,
                    mode=mode,
                    target_path=str(target_dir),
                    backup_path=str(backup_path),
                    compatibility_level=assessment.level,
                    preview=preview,
                    verification=verification,
                )

    def uninstall(self, target_dir: Path, platform_id: str) -> InstallResult:
        """Remove ONLY verified UASE-managed files recorded in .uase-install-manifest.json."""
        target = target_dir.resolve()
        with storage_operation_lock(self.paths.data_dir):
            self._ensure_restore_recovered()
            checked = self._verify_external_target_contract(
                target, platform_id, require_journal_verified=True
            )

            if checked["mode"] == "symlink":
                op_id = self._begin_install_operation(
                    action="uninstall",
                    platform_id=platform_id,
                    skill_name=checked["skill_name"],
                    scope="project",
                    target_path=target,
                    backup_path=None,
                    mode="symlink",
                )
                try:
                    target.unlink()
                except Exception as exc:
                    try:
                        self._finalize_install_operation(op_id, status="failed", verified=False, error=str(exc))
                    except InstallStateError:
                        pass
                    raise
                self._finalize_install_operation(op_id, status="completed", verified=True, tree_hash_v2=None)
                return InstallResult(
                    action="uninstall",
                    dry_run=False,
                    platform_id=platform_id,
                    skill_name=checked["skill_name"],
                    scope="project",
                    mode="symlink",
                    target_path=str(target),
                    compatibility_level=CompatibilityLevel.NATIVE_SUPPORTED,
                    notes=["Removed symlink without deleting linked storage."],
                )

            skill_name = checked["skill_name"]
            managed = checked["managed_files"]
            pre_hash = checked["tree_hash_v2"]
            manifest_file = checked["manifest_file"]
            backup_path = self._backup_existing_target(target, platform_id, skill_name, label="uninstall")

            op_id = self._begin_install_operation(
                action="uninstall",
                platform_id=platform_id,
                skill_name=skill_name,
                scope="project",
                target_path=target,
                backup_path=backup_path,
                mode="copy",
                tree_hash_v2=pre_hash,
            )

            try:
                for rel in sorted(managed):
                    candidate = ensure_within_base(target, target / rel)
                    if candidate.is_file():
                        candidate.unlink()
                manifest_file.unlink(missing_ok=True)

                for dir_path in sorted((p for p in target.rglob("*") if p.is_dir()), reverse=True):
                    try:
                        dir_path.rmdir()
                    except OSError:
                        pass

                preserved: list[str] = []
                if target.exists():
                    preserved = sorted(
                        p.relative_to(target).as_posix()
                        for p in target.rglob("*")
                        if p.is_file()
                    )
                    if not preserved:
                        try:
                            target.rmdir()
                        except OSError:
                            pass
            except Exception as exc:
                backup_skill = backup_path / "skill"
                if backup_skill.is_dir():
                    for rel in sorted(managed | {".uase-install-manifest.json"}):
                        src_item = backup_skill / rel
                        if src_item.is_file():
                            try:
                                dst_item = ensure_within_base(target, target / rel)
                                dst_item.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(src_item, dst_item)
                            except OSError:
                                pass
                try:
                    self._finalize_install_operation(
                        op_id,
                        status="failed",
                        verified=False,
                        tree_hash_v2=pre_hash,
                        error=str(exc),
                    )
                except InstallStateError:
                    pass
                raise

            self._finalize_install_operation(op_id, status="completed", verified=True, tree_hash_v2=None)
            return InstallResult(
                action="uninstall",
                dry_run=False,
                platform_id=platform_id,
                skill_name=skill_name,
                scope="project",
                target_path=str(target),
                backup_path=str(backup_path),
                compatibility_level=CompatibilityLevel.NATIVE_SUPPORTED,
                preserved_unmanaged_files=preserved,
                notes=(
                    [f"Preserved {len(preserved)} unmanaged file(s)."]
                    if preserved
                    else ["Cleanly uninstalled all UASE-managed files."]
                ),
            )

    def rollback(self, backup_dir: Path) -> InstallResult:
        """Restore target directory from an installer backup after full pre-mutation validation."""
        with storage_operation_lock(self.paths.data_dir):
            self._ensure_restore_recovered()
            b_dir = ensure_within_base(self.paths.backups_dir, backup_dir)
            manifest_file = b_dir / "install-backup.json"
            if not manifest_file.is_file():
                raise ValueError(f"Invalid installer backup directory: {b_dir}")

            try:
                manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid installer backup manifest JSON: {manifest_file}") from exc
            if not isinstance(manifest, dict):
                raise ValueError(f"Invalid installer backup manifest format: {manifest_file}")

            raw_target = manifest.get("target_path")
            if not isinstance(raw_target, str) or not raw_target.strip() or "\x00" in raw_target:
                raise ValueError(f"Installer backup manifest missing valid target_path: {manifest_file}")
            if ".." in Path(raw_target).parts:
                raise PathSafetyError(f"Unsafe traversal in installer backup target_path: {raw_target}")
            target = Path(raw_target).resolve()
            if target == target.parent:
                raise PathSafetyError(f"Refusing to rollback filesystem root: {target}")

            platform_id = manifest.get("platform_id")
            skill_name = manifest.get("skill_name")
            if not isinstance(platform_id, str) or not platform_id.strip():
                raise ValueError(f"Installer backup manifest missing valid platform_id: {manifest_file}")
            if not isinstance(skill_name, str) or not skill_name.strip():
                raise ValueError(f"Installer backup manifest missing valid skill_name: {manifest_file}")

            latest_rec = self._latest_target_record(platform_id, target)
            if latest_rec is not None and (
                latest_rec.get("revalidation_required") or latest_rec.get("external_target_verified") is False
            ):
                raise InstallSecurityError(
                    f"Target '{target}' has an unverified/restored installation record; "
                    "run revalidate_installation() or inspect target manually before rollback."
                )
            if target.is_dir() and not target.is_symlink() and (target / ".uase-install-manifest.json").is_file():
                live_manifest = json.loads((target / ".uase-install-manifest.json").read_text(encoding="utf-8"))
                if (
                    isinstance(live_manifest, dict)
                    and live_manifest.get("managed_by") == "uase"
                    and (
                        live_manifest.get("platform_id") != platform_id
                        or live_manifest.get("skill_name") != skill_name
                    )
                ):
                    raise InstallSecurityError(
                        f"Target manifest identity ({live_manifest.get('platform_id')}/{live_manifest.get('skill_name')}) "
                        f"does not match backup ({platform_id}/{skill_name})."
                    )

            existed = bool(manifest.get("existed", False))
            expected_hash: str | None = None
            content_dir = b_dir / "skill"
            if existed:
                if not content_dir.is_dir():
                    raise ValueError(f"Missing backup skill snapshot in {b_dir}")
                if detect_symlinks(content_dir):
                    raise InstallSecurityError(f"Blocked rollback from backup containing symlinks: {content_dir}")
                raw_hash = manifest.get("tree_hash_v2")
                if not isinstance(raw_hash, str) or not raw_hash.strip():
                    raise ValueError(f"Installer backup manifest missing valid tree_hash_v2: {manifest_file}")
                expected_hash = raw_hash
                if compute_tree_hash_v2(content_dir) != expected_hash:
                    raise RuntimeError("Installer rollback integrity check failed: tree_hash_v2 mismatch.")

            op_id = self._begin_install_operation(
                action="rollback",
                platform_id=platform_id,
                skill_name=skill_name,
                scope="unknown",
                target_path=target,
                backup_path=b_dir,
                mode="copy",
                tree_hash_v2=expected_hash,
            )

            if not existed:
                try:
                    if target.is_symlink() or target.is_dir():
                        safe_rmtree_no_follow(target)
                except Exception as exc:
                    try:
                        self._finalize_install_operation(op_id, status="failed", verified=False, error=str(exc))
                    except InstallStateError:
                        pass
                    raise
                self._finalize_install_operation(op_id, status="completed", verified=True, tree_hash_v2=None)
                return InstallResult(
                    action="rollback",
                    dry_run=False,
                    platform_id=platform_id,
                    skill_name=skill_name,
                    scope="unknown",
                    target_path=str(target),
                    backup_path=str(b_dir),
                    compatibility_level=CompatibilityLevel.NATIVE_SUPPORTED,
                    notes=["Target did not exist prior to install; removed cleanly on rollback."],
                )

            target.parent.mkdir(parents=True, exist_ok=True)
            temp_target = target.parent / f".{target.name}.{uuid.uuid4().hex[:6]}.rollback_staging"
            displaced_old: Path | None = None
            try:
                _safe_copy_tree(content_dir, temp_target)
                staged_hash = compute_tree_hash_v2(temp_target)
                if staged_hash != expected_hash:
                    raise RuntimeError("Installer rollback staging integrity check failed: tree_hash_v2 mismatch.")
                if target.exists() or target.is_symlink():
                    displaced_old = target.parent / f".{target.name}.{uuid.uuid4().hex[:6]}.old"
                    _replace_with_windows_retry(target, displaced_old)
                _replace_with_windows_retry(temp_target, target)
                restored_hash = compute_tree_hash_v2(target)
                if restored_hash != expected_hash:
                    raise RuntimeError("Installer rollback integrity check failed: tree_hash_v2 mismatch.")
                if displaced_old and (displaced_old.exists() or displaced_old.is_symlink()):
                    safe_rmtree_no_follow(displaced_old)
            except Exception as exc:
                if displaced_old and (displaced_old.exists() or displaced_old.is_symlink()) and not (target.exists() or target.is_symlink()):
                    try:
                        _replace_with_windows_retry(displaced_old, target)
                    except OSError:
                        pass
                if temp_target.exists() or temp_target.is_symlink():
                    safe_rmtree_no_follow(temp_target)
                try:
                    self._finalize_install_operation(op_id, status="failed", verified=False, error=str(exc))
                except InstallStateError:
                    pass
                raise

            self._finalize_install_operation(
                op_id,
                status="completed",
                verified=True,
                tree_hash_v2=restored_hash,
            )
            return InstallResult(
                action="rollback",
                dry_run=False,
                platform_id=platform_id,
                skill_name=skill_name,
                scope="unknown",
                target_path=str(target),
                backup_path=str(b_dir),
                compatibility_level=CompatibilityLevel.NATIVE_SUPPORTED,
                verification=VerificationResult(
                    verified=True,
                    platform_id=platform_id,
                    target_path=str(target),
                    tree_hash_v2=restored_hash,
                    details="Rollback restored exact pre-install tree hash.",
                ),
            )
