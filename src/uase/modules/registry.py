"""Module 7 — Local Skills Registry backed by SQLite FTS5, versioned storage, and safe backup/restore."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
import warnings
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from uase import __version__
from uase.core.config import UasePaths
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.hashing import EXCLUDED_SEGMENTS, compute_tree_hash_v2, sha256_bytes
from uase.core.models import RegistryEntry, ResourceKind, SecurityReport, utc_now_iso
from uase.core.storage import (
    atomic_write_text,
    file_lock,
    recover_from_restore_journal,
    recover_interrupted_restore as _shared_recover_interrupted_restore,
    replace_with_retry,
    safe_copy_tree,
    safe_rmtree_no_follow,
    sqlite_connect,
    sqlite_integrity_ok,
    sqlite_online_backup,
    storage_operation_lock,
)
from uase.security.path_guard import PathSafetyError, ensure_within_base, validate_archive_member
from uase.security.scanner import scan_skill_directory

BACKUP_SCHEMA_VERSION = 2
_WINDOWS_PATH_RE = re.compile(r"^[a-zA-Z]:[\\/]")
_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9._-]")
_BACKUP_EXCLUDED_FILES = frozenset({".DS_Store"})
_BACKUP_EXCLUDED_SUFFIXES = frozenset({".pyc", ".tmp", ".lock"})


class RegistrySecurityError(RuntimeError):
    """Raised when attempting to register or import an unsafe skill without explicit override."""


def _safe_copy_tree(src_dir: Path, dest_dir: Path) -> None:
    """Copy regular files from src_dir to dest_dir, skipping symlinks and build artifacts."""
    safe_copy_tree(src_dir, dest_dir)


def _is_local_path_value(value: str | None) -> bool:
    if not value:
        return False
    raw = value.strip()
    if raw.startswith("file://") or _WINDOWS_PATH_RE.match(raw) or raw.startswith(("/", "\\\\")):
        return True
    return Path(raw).is_absolute()


def _sanitize_id_segment(skill_id: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in skill_id)


def _sanitize_ver_segment(version: str) -> str:
    return "".join(c if c.isalnum() or c in ".-_" else "_" for c in version)


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def _hash_dir_files(root: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return result
    for item in sorted(root.rglob("*")):
        if item.is_symlink() or not item.is_file():
            continue
        rel = item.relative_to(root).as_posix()
        data = item.read_bytes()
        result[rel] = {"size": len(data), "sha256": sha256_bytes(data)}
    return result


class SkillsRegistry:
    """Persistent local skills registry using SQLite FTS5 and versioned filesystem snapshots."""

    def __init__(self, paths: UasePaths | None = None) -> None:
        self.paths = paths or UasePaths.resolve()
        self.paths.ensure_dirs()
        self.recover_interrupted_restore()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with sqlite_connect(self.paths.db_path, timeout=30.0) as conn:
            yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS skills (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    version TEXT NOT NULL,
                    source TEXT NOT NULL,
                    source_url TEXT,
                    resource_kind TEXT NOT NULL,
                    license TEXT,
                    added_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    test_status TEXT NOT NULL,
                    security_status TEXT NOT NULL,
                    compatible_platforms TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    category TEXT NOT NULL,
                    edit_history TEXT NOT NULL,
                    relations TEXT NOT NULL,
                    tree_hash TEXT,
                    storage_path TEXT,
                    archived INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
                    id UNINDEXED,
                    name,
                    description,
                    tags,
                    category,
                    source
                )
                """
            )

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> RegistryEntry:
        return RegistryEntry(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            version=row["version"],
            source=row["source"],
            source_url=row["source_url"],
            resource_kind=ResourceKind(row["resource_kind"]),
            license=row["license"],
            added_at=row["added_at"],
            updated_at=row["updated_at"],
            test_status=row["test_status"],
            security_status=row["security_status"],
            compatible_platforms=json.loads(row["compatible_platforms"]),
            tags=json.loads(row["tags"]),
            category=row["category"],
            edit_history=json.loads(row["edit_history"]),
            relations=json.loads(row["relations"]),
            tree_hash=row["tree_hash"],
            storage_path=row["storage_path"],
            archived=bool(row["archived"]),
        )

    def _sync_fts(self, conn: sqlite3.Connection, entry: RegistryEntry) -> None:
        conn.execute("DELETE FROM skills_fts WHERE id = ?", (entry.id,))
        conn.execute(
            "INSERT INTO skills_fts (id, name, description, tags, category, source) VALUES (?, ?, ?, ?, ?, ?)",
            (entry.id, entry.name, entry.description, " ".join(entry.tags), entry.category, entry.source),
        )

    def _upsert_row(self, entry: RegistryEntry) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO skills (
                    id, name, description, version, source, source_url, resource_kind,
                    license, added_at, updated_at, test_status, security_status,
                    compatible_platforms, tags, category, edit_history, relations,
                    tree_hash, storage_path, archived
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    description=excluded.description,
                    version=excluded.version,
                    source=excluded.source,
                    source_url=excluded.source_url,
                    resource_kind=excluded.resource_kind,
                    license=excluded.license,
                    updated_at=excluded.updated_at,
                    test_status=excluded.test_status,
                    security_status=excluded.security_status,
                    compatible_platforms=excluded.compatible_platforms,
                    tags=excluded.tags,
                    category=excluded.category,
                    edit_history=excluded.edit_history,
                    relations=excluded.relations,
                    tree_hash=excluded.tree_hash,
                    storage_path=excluded.storage_path,
                    archived=excluded.archived
                """,
                (
                    entry.id,
                    entry.name,
                    entry.description,
                    entry.version,
                    entry.source,
                    entry.source_url,
                    entry.resource_kind.value,
                    entry.license,
                    entry.added_at,
                    entry.updated_at,
                    entry.test_status,
                    entry.security_status,
                    json.dumps(entry.compatible_platforms),
                    json.dumps(entry.tags),
                    entry.category,
                    json.dumps(entry.edit_history),
                    json.dumps(entry.relations),
                    entry.tree_hash,
                    entry.storage_path,
                    int(entry.archived),
                ),
            )
            self._sync_fts(conn, entry)

    def register_skill_dir(
        self,
        skill_dir: Path,
        entry: RegistryEntry,
        allow_flagged: bool = False,
    ) -> tuple[RegistryEntry, SecurityReport]:
        """Scan, snapshot, and register a skill directory into the local versioned store."""
        security = scan_skill_directory(skill_dir)
        if not security.passed and not allow_flagged:
            raise RegistrySecurityError(
                f"Blocked registration of '{entry.id}': security risk={security.risk_level} "
                f"({len(security.findings)} finding(s))."
            )
        if entry.resource_kind == ResourceKind.NATIVE_SKILL:
            skill_md = Path(skill_dir) / "SKILL.md"
            if not skill_md.is_file():
                raise ValueError(f"Invalid skill '{entry.id}': SKILL.md not found in {skill_dir}.")
            fm = parse_and_validate_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            if not fm.valid:
                raise ValueError(
                    f"Invalid skill '{entry.id}' frontmatter: {'; '.join(fm.errors)}"
                )

        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            existing = self.get(entry.id)
            now = utc_now_iso()
            safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in entry.id)
            safe_ver = "".join(c if c.isalnum() or c in ".-_" else "_" for c in entry.version)
            dest_dir = ensure_within_base(self.paths.skills_dir, self.paths.skills_dir / safe_id / safe_ver)
            _safe_copy_tree(skill_dir, dest_dir)

            tree_hash = compute_tree_hash_v2(dest_dir)
            history = list(existing.edit_history) if existing else list(entry.edit_history)
            history.append({
                "timestamp": now,
                "action": "update" if existing else "register",
                "version": entry.version,
                "tree_hash": tree_hash,
            })

            stored = entry.model_copy(
                update={
                    "added_at": existing.added_at if existing else now,
                    "updated_at": now,
                    "security_status": security.risk_level,
                    "tree_hash": tree_hash,
                    "storage_path": str(dest_dir),
                    "edit_history": history,
                }
            )
            self._upsert_row(stored)
            return stored, security

    def get(self, skill_id: str) -> RegistryEntry | None:
        """Retrieve a single skill record by ID."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
        return self._row_to_entry(row) if row else None

    @staticmethod
    def _build_fts5_query(query: str) -> str:
        """Build a safe FTS5 MATCH expression, ignoring standalone quotes/punctuation."""
        tokens: list[str] = []
        for raw_token in query.split():
            clean = raw_token.replace('"', "").strip()
            if clean and any(ch.isalnum() for ch in clean):
                tokens.append(f'"{clean}"*')
        return " ".join(tokens)

    def search(
        self,
        query: str = "",
        category: str | None = None,
        tag: str | None = None,
        include_archived: bool = False,
    ) -> list[RegistryEntry]:
        """Search registry using FTS5 full-text matching and optional filters."""
        clauses: list[str] = []
        params: list[str] = []

        if query.strip():
            fts_terms = self._build_fts5_query(query)
            if not fts_terms:
                return []
            sql = (
                "SELECT s.* FROM skills s JOIN skills_fts f ON s.id = f.id "
                "WHERE skills_fts MATCH ?"
            )
            params.append(fts_terms)
        else:
            sql = "SELECT s.* FROM skills s WHERE 1=1"

        if not include_archived:
            clauses.append("s.archived = 0")
        if category:
            clauses.append("LOWER(s.category) = LOWER(?)")
            params.append(category)

        if clauses:
            sql += " AND " + " AND ".join(clauses)
        sql += " ORDER BY s.updated_at DESC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        entries = [self._row_to_entry(r) for r in rows]
        if tag:
            entries = [e for e in entries if tag.lower() in [t.lower() for t in e.tags]]
        return entries

    def update_tags(self, skill_id: str, tags: list[str]) -> RegistryEntry:
        """Replace or update tags on an existing skill."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            entry = self.get(skill_id)
            if not entry:
                raise KeyError(f"Skill '{skill_id}' not found in registry.")
            clean_tags = sorted({t.strip() for t in tags if t.strip()})
            updated = entry.model_copy(update={"tags": clean_tags, "updated_at": utc_now_iso()})
            self._upsert_row(updated)
            return updated

    def set_archived(self, skill_id: str, archived: bool = True) -> RegistryEntry:
        """Archive or unarchive a skill in the registry."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            entry = self.get(skill_id)
            if not entry:
                raise KeyError(f"Skill '{skill_id}' not found in registry.")
            updated = entry.model_copy(update={"archived": archived, "updated_at": utc_now_iso()})
            self._upsert_row(updated)
            return updated

    def add_relation(self, source_id: str, target_id: str, relation_type: str) -> RegistryEntry:
        """Record a typed relationship (e.g. depends_on, complements, derived_from) between skills."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            entry = self.get(source_id)
            if not entry:
                raise KeyError(f"Skill '{source_id}' not found in registry.")
            rel = {"target_id": target_id, "type": relation_type}
            relations = list(entry.relations)
            if rel not in relations:
                relations.append(rel)
            updated = entry.model_copy(update={"relations": relations, "updated_at": utc_now_iso()})
            self._upsert_row(updated)
            return updated

    @property
    def _restore_journal_path(self) -> Path:
        return self.paths.data_dir / ".uase-restore-journal.json"

    @property
    def _installs_file(self) -> Path:
        return self.paths.data_dir / "installs.json"

    @property
    def _updates_db_file(self) -> Path:
        return self.paths.data_dir / "updates.db"

    def _copy_backup_dir_filtered(self, src_dir: Path, dest_dir: Path) -> None:
        safe_copy_tree(
            src_dir,
            dest_dir,
            exclude_names=EXCLUDED_SEGMENTS,
            exclude_suffixes=_BACKUP_EXCLUDED_SUFFIXES,
            exclude_files=_BACKUP_EXCLUDED_FILES,
        )

    def _rebind_staged_registry_paths(self, staged_db: Path, staged_skills_dir: Path) -> list[str]:
        """Rebind storage_path inside staged registry.db to self.paths.skills_dir cleanly."""
        rebound_ids: list[str] = []
        with sqlite_connect(staged_db, timeout=30.0) as conn:
            rows = conn.execute("SELECT id, version, storage_path FROM skills").fetchall()
            for row in rows:
                skill_id = str(row["id"])
                version = str(row["version"])
                safe_id = _sanitize_id_segment(skill_id)
                safe_ver = _sanitize_ver_segment(version)
                candidate_staged = (
                    ensure_within_base(staged_skills_dir, staged_skills_dir / safe_id / safe_ver)
                    if staged_skills_dir.is_dir()
                    else None
                )
                target_bound = ensure_within_base(self.paths.skills_dir, self.paths.skills_dir / safe_id / safe_ver)
                if candidate_staged is not None and candidate_staged.is_dir():
                    new_storage: str | None = str(target_bound)
                    if row["storage_path"] != new_storage:
                        conn.execute("UPDATE skills SET storage_path = ? WHERE id = ?", (new_storage, skill_id))
                        rebound_ids.append(skill_id)
                elif row["storage_path"]:
                    # Never keep an untrusted external absolute path from another machine/backup
                    try:
                        ensure_within_base(self.paths.skills_dir, Path(str(row["storage_path"])))
                    except PathSafetyError:
                        conn.execute("UPDATE skills SET storage_path = NULL WHERE id = ?", (skill_id,))
        return rebound_ids

    def _validate_live_state_after_restore(
        self,
        *,
        check_updates: bool,
        check_installs: bool,
    ) -> None:
        if self.paths.db_path.is_file():
            ok, detail = sqlite_integrity_ok(self.paths.db_path)
            if not ok:
                raise RuntimeError(f"Restored registry.db failed integrity check: {detail}")
        if check_updates and self._updates_db_file.is_file():
            ok, detail = sqlite_integrity_ok(self._updates_db_file)
            if not ok:
                raise RuntimeError(f"Restored updates.db failed integrity check: {detail}")
        if check_installs and self._installs_file.is_file():
            parsed = json.loads(self._installs_file.read_text(encoding="utf-8"))
            if not isinstance(parsed, list) or any(not isinstance(item, dict) for item in parsed):
                raise RuntimeError("Restored installs.json failed JSON array schema check.")

    def _create_pre_restore_recovery_point(
        self,
        *,
        restore_updates: bool,
        restore_installs: bool,
        restore_snapshots: bool,
    ) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        uid = uuid.uuid4().hex[:8]
        recovery_dir = ensure_within_base(
            self.paths.backups_dir,
            self.paths.backups_dir / f"pre-restore-{stamp}-{uid}",
        )
        recovery_dir.mkdir(parents=True, exist_ok=True)
        existed_before: dict[str, bool] = {}

        if self.paths.db_path.is_file():
            existed_before["registry.db"] = True
            sqlite_online_backup(self.paths.db_path, recovery_dir / "registry.db")
        else:
            existed_before["registry.db"] = False

        if self.paths.skills_dir.is_dir():
            existed_before["skills"] = True
            self._copy_backup_dir_filtered(self.paths.skills_dir, recovery_dir / "skills")
        else:
            existed_before["skills"] = False

        if restore_updates:
            if self._updates_db_file.is_file():
                existed_before["updates.db"] = True
                sqlite_online_backup(self._updates_db_file, recovery_dir / "updates.db")
            else:
                existed_before["updates.db"] = False

        if restore_installs:
            with file_lock(self.paths.data_dir / "installs.json.lock"):
                if self._installs_file.is_file():
                    existed_before["installs.json"] = True
                    shutil.copy2(self._installs_file, recovery_dir / "installs.json")
                else:
                    existed_before["installs.json"] = False

        if restore_snapshots:
            for snap_sub in ("edits", "installs"):
                live_sub = self.paths.backups_dir / snap_sub
                key = f"backups/{snap_sub}"
                if live_sub.is_dir():
                    existed_before[key] = True
                    self._copy_backup_dir_filtered(live_sub, recovery_dir / "backups" / snap_sub)
                else:
                    existed_before[key] = False

        checksums = _hash_dir_files(recovery_dir)
        manifest = {
            "schema_version": 1,
            "created_at": utc_now_iso(),
            "existed_before": existed_before,
            "files": checksums,
        }
        atomic_write_text(recovery_dir / "recovery-manifest.json", json.dumps(manifest, indent=2))

        # Verify recovery point readability immediately
        loaded = json.loads((recovery_dir / "recovery-manifest.json").read_text(encoding="utf-8"))
        for rel, meta in loaded["files"].items():
            target = ensure_within_base(recovery_dir, recovery_dir / rel)
            if not target.is_file() or sha256_bytes(target.read_bytes()) != meta["sha256"]:
                raise RuntimeError(f"Pre-restore recovery verification failed for {rel}.")
        return recovery_dir

    def _rebind_restored_installs_records(
        self,
        staged_installs: Path,
        staged_backups_installs: Path | None,
        restore_snapshots: bool,
    ) -> list[dict[str, Any]]:
        """Mark restored external installation records as requiring revalidation and clear stale backup links."""
        parsed = json.loads(staged_installs.read_text(encoding="utf-8"))
        updated: list[dict[str, Any]] = []
        for raw_rec in parsed:
            rec = dict(raw_rec)
            # External target_path values remain machine-local and are never trusted automatically after restore
            rec["external_target_verified"] = False
            rec["revalidation_required"] = True
            rec["origin_scope"] = "restored_machine_local"

            rebound_backup: str | None = None
            raw_backup = rec.get("backup_path")
            if (
                restore_snapshots
                and isinstance(raw_backup, str)
                and raw_backup.strip()
                and staged_backups_installs is not None
                and staged_backups_installs.is_dir()
            ):
                b_parts = Path(raw_backup.replace("\\", "/")).parts
                if len(b_parts) >= 3:
                    # Try matching relative tail <platform_id>/<skill_name>/<leaf>
                    rel_tail = Path(b_parts[-3]) / b_parts[-2] / b_parts[-1]
                    try:
                        staged_cand = ensure_within_base(
                            staged_backups_installs, staged_backups_installs / rel_tail
                        )
                        if staged_cand.is_dir():
                            live_cand = ensure_within_base(
                                self.paths.backups_dir / "installs",
                                self.paths.backups_dir / "installs" / rel_tail,
                            )
                            rebound_backup = str(live_cand)
                    except PathSafetyError:
                        rebound_backup = None
            rec["backup_path"] = rebound_backup
            updated.append(rec)
        return updated

    def _recover_from_journal(self, journal: dict[str, Any]) -> None:
        recover_from_restore_journal(
            data_dir=self.paths.data_dir,
            backups_dir=self.paths.backups_dir,
            db_path=self.paths.db_path,
            skills_dir=self.paths.skills_dir,
            journal=journal,
        )

    def recover_interrupted_restore(self) -> bool:
        """Detect an incomplete restore journal at startup and idempotently recover prior state."""
        return _shared_recover_interrupted_restore(
            data_dir=self.paths.data_dir,
            backups_dir=self.paths.backups_dir,
            db_path=self.paths.db_path,
            skills_dir=self.paths.skills_dir,
        )

    def backup(self, dest_zip: Path | None = None, *, include_snapshots: bool = True) -> Path:
        """Create an atomic, manifest-verified backup archive of UASE stores under cooperative lock."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            archive_path = (dest_zip or (self.paths.backups_dir / f"uase-backup-{stamp}.zip")).resolve()
            archive_path.parent.mkdir(parents=True, exist_ok=True)

            with tempfile.TemporaryDirectory(dir=self.paths.cache_dir, prefix="backup_") as stage_raw:
                stage = Path(stage_raw)
                components: dict[str, bool] = {
                    "registry_db": False,
                    "updates_db": False,
                    "installs_json": False,
                    "skills_dir": False,
                    "snapshots": False,
                }

                if self.paths.db_path.is_file():
                    sqlite_online_backup(self.paths.db_path, stage / "registry.db")
                    components["registry_db"] = True

                if self._updates_db_file.is_file():
                    sqlite_online_backup(self._updates_db_file, stage / "updates.db")
                    components["updates_db"] = True

                with file_lock(self.paths.data_dir / "installs.json.lock"):
                    if self._installs_file.is_file():
                        shutil.copy2(self._installs_file, stage / "installs.json")
                        components["installs_json"] = True

                if self.paths.skills_dir.is_dir():
                    self._copy_backup_dir_filtered(self.paths.skills_dir, stage / "skills")
                    if any((stage / "skills").rglob("*")):
                        components["skills_dir"] = True

                if include_snapshots:
                    copied_any_snap = False
                    for snap_sub in ("edits", "installs"):
                        src_sub = self.paths.backups_dir / snap_sub
                        if src_sub.is_dir():
                            self._copy_backup_dir_filtered(src_sub, stage / "backups" / snap_sub)
                            copied_any_snap = True
                    components["snapshots"] = copied_any_snap

                files_meta: list[dict[str, Any]] = []
                for item in sorted(stage.rglob("*")):
                    if item.is_symlink() or not item.is_file():
                        continue
                    rel = item.relative_to(stage).as_posix()
                    data = item.read_bytes()
                    files_meta.append({
                        "path": rel,
                        "size": len(data),
                        "sha256": sha256_bytes(data),
                    })

                manifest = {
                    "schema_version": BACKUP_SCHEMA_VERSION,
                    "uase_version": __version__,
                    "created_at": utc_now_iso(),
                    "include_snapshots": include_snapshots,
                    "external_targets_included": False,
                    "portable_components": ["registry_db", "skills_dir", "updates_db"],
                    "machine_local_components": ["installs_json", "snapshots"],
                    "components": components,
                    "files": files_meta,
                }
                manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")

                tmp_zip = archive_path.with_name(
                    f".{archive_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
                )
                try:
                    with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                        zf.writestr("uase-backup-manifest.json", manifest_bytes)
                        for meta in files_meta:
                            zf.write(stage / meta["path"], meta["path"])

                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        parsed_manifest = json.loads(zf.read("uase-backup-manifest.json").decode("utf-8"))
                        for meta in parsed_manifest["files"]:
                            payload = zf.read(meta["path"])
                            if len(payload) != meta["size"] or sha256_bytes(payload) != meta["sha256"]:
                                raise RuntimeError(f"Backup verification failed on {meta['path']}.")

                    replace_with_retry(tmp_zip, archive_path)
                except Exception:
                    if tmp_zip.exists():
                        tmp_zip.unlink(missing_ok=True)
                    raise

            return archive_path

    def restore(self, backup_zip: Path) -> dict[str, Any]:
        """Validate backup integrity completely, snapshot current state, and perform recoverable restore."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            return self._restore_locked(backup_zip)

    def _restore_locked(self, backup_zip: Path) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(dir=self.paths.cache_dir, prefix="restore_") as stage_raw:
            stage = Path(stage_raw)
            seen_members: set[str] = set()

            with zipfile.ZipFile(backup_zip, "r") as zf:
                members = zf.infolist()
                file_members: list[tuple[zipfile.ZipInfo, str]] = []
                for info in members:
                    if info.is_dir():
                        continue
                    if _is_zip_symlink(info):
                        raise PathSafetyError(f"Blocked symlink entry in backup archive: '{info.filename}'")
                    safe_rel = validate_archive_member(info.filename)
                    if not safe_rel:
                        continue
                    if safe_rel in seen_members:
                        raise ValueError(f"Duplicate archive entry detected: '{safe_rel}'")
                    seen_members.add(safe_rel)
                    file_members.append((info, safe_rel))

                has_manifest = "uase-backup-manifest.json" in seen_members
                for _, safe_rel in file_members:
                    if has_manifest:
                        allowed = (
                            safe_rel in {"uase-backup-manifest.json", "registry.db", "updates.db", "installs.json"}
                            or safe_rel.startswith("skills/")
                            or safe_rel.startswith("backups/edits/")
                            or safe_rel.startswith("backups/installs/")
                        )
                    else:
                        allowed = safe_rel == "registry.db" or safe_rel.startswith("skills/")
                    if not allowed:
                        raise ValueError(f"Unexpected entry in registry backup: '{safe_rel}'")

                for info, safe_rel in file_members:
                    target = ensure_within_base(stage, stage / safe_rel)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info.filename))

            warnings_list: list[str] = []
            if has_manifest:
                manifest = json.loads((stage / "uase-backup-manifest.json").read_text(encoding="utf-8"))
                if not isinstance(manifest, dict) or manifest.get("schema_version") != BACKUP_SCHEMA_VERSION:
                    raise ValueError(
                        f"Unsupported backup schema_version: {manifest.get('schema_version') if isinstance(manifest, dict) else None}"
                    )
                files_list = manifest.get("files")
                if not isinstance(files_list, list):
                    raise ValueError("Invalid backup manifest: 'files' must be a list.")

                listed_paths: set[str] = set()
                for entry_meta in files_list:
                    rel = entry_meta.get("path")
                    if not isinstance(rel, str) or rel in listed_paths:
                        raise ValueError(f"Invalid or duplicate manifest file entry: {rel}")
                    listed_paths.add(rel)
                    staged_file = ensure_within_base(stage, stage / rel)
                    if not staged_file.is_file():
                        raise ValueError(f"Backup missing file declared in manifest: {rel}")
                    raw_bytes = staged_file.read_bytes()
                    if len(raw_bytes) != entry_meta.get("size") or sha256_bytes(raw_bytes) != entry_meta.get("sha256"):
                        raise ValueError(f"Backup checksum/size mismatch for '{rel}'.")

                extra_files = seen_members - listed_paths - {"uase-backup-manifest.json"}
                if extra_files:
                    raise ValueError(f"Backup contains unlisted archive entries: {sorted(extra_files)}")

                components = manifest.get("components", {})
                if not (stage / "registry.db").is_file():
                    raise ValueError("Invalid v2 backup: missing required registry.db.")
                restore_updates = bool(components.get("updates_db")) or (stage / "updates.db").is_file()
                restore_installs = bool(components.get("installs_json")) or (stage / "installs.json").is_file()
                restore_snapshots = bool(manifest.get("include_snapshots", False))
            else:
                warnings_list.append(
                    "Legacy v1 backup detected: archive checksums, updates.db, installs.json, and snapshots are unavailable."
                )
                restore_updates = False
                restore_installs = False
                restore_snapshots = False

            staged_db = stage / "registry.db"
            if staged_db.is_file():
                ok, detail = sqlite_integrity_ok(staged_db)
                if not ok:
                    raise ValueError(f"Staged registry.db failed integrity check: {detail}")
            elif not (stage / "skills").is_dir():
                raise ValueError("Backup contains neither registry.db nor skills/ directory.")

            staged_updates = stage / "updates.db"
            if staged_updates.is_file():
                ok, detail = sqlite_integrity_ok(staged_updates)
                if not ok:
                    raise ValueError(f"Staged updates.db failed integrity check: {detail}")

            staged_installs = stage / "installs.json"
            if staged_installs.is_file():
                parsed_inst = json.loads(staged_installs.read_text(encoding="utf-8"))
                if not isinstance(parsed_inst, list) or any(not isinstance(i, dict) for i in parsed_inst):
                    raise ValueError("Staged installs.json is not a valid JSON array of objects.")

            # Validate included backup snapshot manifests when present
            for snap_manifest in list((stage / "backups").glob("edits/*/snapshot-manifest.json")) + list(
                (stage / "backups").glob("installs/*/*/install-backup.json")
            ):
                if not isinstance(json.loads(snap_manifest.read_text(encoding="utf-8")), dict):
                    raise ValueError(f"Invalid staged snapshot manifest: {snap_manifest}")

            staged_skills = stage / "skills"
            rebound_ids: list[str] = []
            if staged_db.is_file():
                rebound_ids = self._rebind_staged_registry_paths(staged_db, staged_skills)

            # Create durable recovery point BEFORE mutating any live component
            recovery_dir = self._create_pre_restore_recovery_point(
                restore_updates=restore_updates,
                restore_installs=restore_installs,
                restore_snapshots=restore_snapshots,
            )

            uid = uuid.uuid4().hex[:8]
            op_id = f"restore-{uid}"
            temp_paths: list[str] = []
            registry_new = self.paths.data_dir / f".registry.db.restore.{uid}.new"
            skills_new = self.paths.data_dir / f".skills.restore.{uid}.new"
            skills_old = self.paths.data_dir / f".skills.old.{uid}"
            updates_new = self.paths.data_dir / f".updates.db.restore.{uid}.new"
            installs_new = self.paths.data_dir / f".installs.json.restore.{uid}.new"
            edits_new = self.paths.backups_dir / f".edits.restore.{uid}.new"
            edits_old = self.paths.backups_dir / f".edits.old.{uid}"
            installs_bk_new = self.paths.backups_dir / f".installs.restore.{uid}.new"
            installs_bk_old = self.paths.backups_dir / f".installs.old.{uid}"

            if staged_db.is_file():
                sqlite_online_backup(staged_db, registry_new)
                temp_paths.append(str(registry_new))
            if staged_skills.is_dir():
                self._copy_backup_dir_filtered(staged_skills, skills_new)
            else:
                skills_new.mkdir(parents=True, exist_ok=True)
            temp_paths.extend([str(skills_new), str(skills_old)])

            if restore_updates and staged_updates.is_file():
                sqlite_online_backup(staged_updates, updates_new)
                temp_paths.append(str(updates_new))
            if restore_installs and staged_installs.is_file():
                rebound_installs = self._rebind_restored_installs_records(
                    staged_installs,
                    stage / "backups" / "installs",
                    restore_snapshots=restore_snapshots,
                )
                atomic_write_text(installs_new, json.dumps(rebound_installs, indent=2))
                temp_paths.append(str(installs_new))
            if restore_snapshots:
                if (stage / "backups" / "edits").is_dir():
                    self._copy_backup_dir_filtered(stage / "backups" / "edits", edits_new)
                    temp_paths.extend([str(edits_new), str(edits_old)])
                if (stage / "backups" / "installs").is_dir():
                    self._copy_backup_dir_filtered(stage / "backups" / "installs", installs_bk_new)
                    temp_paths.extend([str(installs_bk_new), str(installs_bk_old)])

            journal: dict[str, Any] = {
                "operation_id": op_id,
                "status": "pending",
                "started_at": utc_now_iso(),
                "recovery_dir": str(recovery_dir),
                "temp_paths": temp_paths,
                "completed_steps": [],
            }
            atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))

            try:
                if staged_db.is_file():
                    replace_with_retry(registry_new, self.paths.db_path)
                    journal["completed_steps"].append("registry.db")
                    atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))

                if self.paths.skills_dir.exists() or self.paths.skills_dir.is_symlink():
                    replace_with_retry(self.paths.skills_dir, skills_old)
                replace_with_retry(skills_new, self.paths.skills_dir)
                journal["completed_steps"].append("skills")
                atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))

                if restore_updates:
                    if staged_updates.is_file():
                        replace_with_retry(updates_new, self._updates_db_file)
                    elif self._updates_db_file.is_file():
                        self._updates_db_file.unlink()
                    journal["completed_steps"].append("updates.db")
                    atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))

                if restore_installs:
                    with file_lock(self.paths.data_dir / "installs.json.lock"):
                        if staged_installs.is_file():
                            replace_with_retry(installs_new, self._installs_file)
                        elif self._installs_file.is_file():
                            self._installs_file.unlink()
                    journal["completed_steps"].append("installs.json")
                    atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))

                if restore_snapshots:
                    edits_dir = self.paths.backups_dir / "edits"
                    if (stage / "backups" / "edits").is_dir():
                        if edits_dir.exists() or edits_dir.is_symlink():
                            replace_with_retry(edits_dir, edits_old)
                        replace_with_retry(edits_new, edits_dir)
                    elif edits_dir.exists():
                        safe_rmtree_no_follow(edits_dir)

                    installs_bk_dir = self.paths.backups_dir / "installs"
                    if (stage / "backups" / "installs").is_dir():
                        if installs_bk_dir.exists() or installs_bk_dir.is_symlink():
                            replace_with_retry(installs_bk_dir, installs_bk_old)
                        replace_with_retry(installs_bk_new, installs_bk_dir)
                    elif installs_bk_dir.exists():
                        safe_rmtree_no_follow(installs_bk_dir)
                    journal["completed_steps"].append("snapshots")
                    atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))

                self._validate_live_state_after_restore(
                    check_updates=restore_updates,
                    check_installs=restore_installs,
                )
            except Exception as exc:
                journal["status"] = "recovering"
                journal["error"] = str(exc)
                atomic_write_text(self._restore_journal_path, json.dumps(journal, indent=2))
                try:
                    self._recover_from_journal(journal)
                    self._restore_journal_path.unlink(missing_ok=True)
                except Exception as rec_exc:
                    raise RuntimeError(
                        f"Restore failed ({exc}) and recovery was incomplete ({rec_exc}); "
                        f"recovery evidence preserved at {recovery_dir} (journal: {self._restore_journal_path})."
                    ) from exc
                raise RuntimeError(
                    f"Restore failed and automatically recovered previous state from {recovery_dir}: {exc}"
                ) from exc

            for old_dir in (skills_old, edits_old, installs_bk_old):
                if old_dir.exists() or old_dir.is_symlink():
                    safe_rmtree_no_follow(old_dir)
            self._restore_journal_path.unlink(missing_ok=True)

            return {
                "schema_version": BACKUP_SCHEMA_VERSION if has_manifest else 1,
                "legacy": not has_manifest,
                "recovery_point": str(recovery_dir),
                "rebound_skill_ids": rebound_ids,
                "warnings": warnings_list,
                "verified": True,
            }

    def export_skill_bundle(self, skill_id: str, dest_zip: Path) -> Path:
        """Export a registered skill and portable metadata manifest as an atomic zip bundle."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            entry = self.get(skill_id)
        if not entry:
            raise KeyError(f"Skill '{skill_id}' not found in registry.")

        safe_id = _sanitize_id_segment(entry.id)
        safe_ver = _sanitize_ver_segment(entry.version)
        canonical_dir = ensure_within_base(self.paths.skills_dir, self.paths.skills_dir / safe_id / safe_ver)
        src_dir: Path | None = None
        if canonical_dir.is_dir():
            src_dir = canonical_dir
        elif entry.storage_path:
            candidate = ensure_within_base(self.paths.skills_dir, Path(entry.storage_path))
            if candidate.is_dir():
                src_dir = candidate
        if src_dir is None:
            raise KeyError(f"Skill '{skill_id}' has no stored files to export.")

        portable_source = "local-bundle" if _is_local_path_value(entry.source) else entry.source
        portable_source_url = None if _is_local_path_value(entry.source_url) else entry.source_url
        portable_entry = entry.model_copy(
            update={
                "source": portable_source,
                "source_url": portable_source_url,
                "storage_path": None,
                "tree_hash": compute_tree_hash_v2(src_dir),
            }
        )

        out_zip = dest_zip.resolve()
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = out_zip.with_name(f".{out_zip.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("uase-manifest.json", portable_entry.model_dump_json(indent=2))
                for item in sorted(src_dir.rglob("*")):
                    if item.is_symlink() or not item.is_file():
                        continue
                    rel_parts = item.relative_to(src_dir).parts
                    if any(part in EXCLUDED_SEGMENTS for part in rel_parts):
                        continue
                    if item.name in _BACKUP_EXCLUDED_FILES or item.suffix.lower() in _BACKUP_EXCLUDED_SUFFIXES:
                        continue
                    zf.write(item, f"skill/{item.relative_to(src_dir).as_posix()}")
            replace_with_retry(tmp_zip, out_zip)
        except Exception:
            if tmp_zip.exists():
                tmp_zip.unlink(missing_ok=True)
            raise
        return out_zip

    def import_skill_bundle(
        self,
        bundle_zip: Path,
        allow_flagged: bool = False,
        *,
        overwrite: bool = False,
        allow_hash_mismatch: bool = False,
    ) -> RegistryEntry:
        """Import a skill bundle safely through path, hash, duplicate, and Zero-Trust gates."""
        with storage_operation_lock(self.paths.data_dir):
            self.recover_interrupted_restore()
            return self._import_skill_bundle_locked(
                bundle_zip,
                allow_flagged=allow_flagged,
                overwrite=overwrite,
                allow_hash_mismatch=allow_hash_mismatch,
            )

    def _import_skill_bundle_locked(
        self,
        bundle_zip: Path,
        allow_flagged: bool = False,
        *,
        overwrite: bool = False,
        allow_hash_mismatch: bool = False,
    ) -> RegistryEntry:
        with tempfile.TemporaryDirectory(dir=self.paths.cache_dir, prefix="import_") as stage_raw:
            staging = Path(stage_raw)
            seen_members: set[str] = set()
            with zipfile.ZipFile(bundle_zip, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    if _is_zip_symlink(info):
                        raise PathSafetyError(f"Blocked symlink entry in skill bundle: '{info.filename}'")
                    safe_rel = validate_archive_member(info.filename)
                    if not safe_rel:
                        continue
                    if safe_rel in seen_members:
                        raise ValueError(f"Duplicate entry in skill bundle: '{safe_rel}'")
                    if safe_rel != "uase-manifest.json" and not safe_rel.startswith("skill/"):
                        raise ValueError(f"Unexpected entry in skill bundle: '{safe_rel}'")
                    seen_members.add(safe_rel)
                    target = ensure_within_base(staging, staging / safe_rel)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info.filename))

            manifest_file = staging / "uase-manifest.json"
            skill_root = staging / "skill"
            if not manifest_file.is_file() or not skill_root.is_dir():
                raise ValueError("Invalid UASE bundle: missing uase-manifest.json or skill/ directory.")

            entry = RegistryEntry.model_validate_json(manifest_file.read_text(encoding="utf-8"))
            if not overwrite and self.get(entry.id) is not None:
                raise FileExistsError(
                    f"Skill '{entry.id}' already exists in registry; pass overwrite=True to replace."
                )

            actual_hash = compute_tree_hash_v2(skill_root)
            history = list(entry.edit_history)
            if entry.tree_hash:
                if actual_hash != entry.tree_hash and not allow_hash_mismatch:
                    raise RegistrySecurityError(
                        f"Bundle integrity mismatch for '{entry.id}': "
                        f"declared tree_hash {entry.tree_hash} != actual {actual_hash}."
                    )
            else:
                msg = f"Legacy bundle '{entry.id}' imported without declared tree_hash."
                warnings.warn(msg, UserWarning, stacklevel=2)
                history.append({"timestamp": utc_now_iso(), "action": "import_warning", "warning": msg})

            clean_entry = entry.model_copy(
                update={
                    "storage_path": None,
                    "edit_history": history,
                }
            )
            stored, _ = self.register_skill_dir(skill_root, clean_entry, allow_flagged=allow_flagged)
            return stored
