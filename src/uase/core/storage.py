"""Shared stdlib persistence helpers: atomic writes, cross-process locks, SQLite backup, and recovery."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from uase.core.hashing import EXCLUDED_SEGMENTS, sha256_bytes
from uase.security.path_guard import PathSafetyError, ensure_within_base

if os.name == "nt":
    import msvcrt
else:
    import fcntl


_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_PROCESS_LOCK_STATE: dict[tuple[int, str], list[Any]] = {}

BACKUP_EXCLUDED_FILES = frozenset({".DS_Store"})
BACKUP_EXCLUDED_SUFFIXES = frozenset({".pyc", ".tmp", ".lock"})


def _get_thread_lock(lock_key: str) -> threading.RLock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(lock_key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[lock_key] = lock
        return lock


def replace_with_retry(src: Path, dest: Path, attempts: int | None = None) -> None:
    """Replace dest with src, retrying transient Windows file-lock PermissionErrors."""
    max_attempts = attempts if attempts is not None else (8 if os.name == "nt" else 1)
    for attempt in range(1, max_attempts + 1):
        try:
            os.replace(src, dest)
            return
        except PermissionError:
            if attempt >= max_attempts:
                raise
            time.sleep(attempt * 0.02)


def atomic_write_bytes(dest: Path, data: bytes) -> None:
    """Atomically write bytes to dest via a sibling temp file, fsync, and os.replace."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_name(f".{dest.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp_path, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(dest: Path, text: str, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text to dest via a sibling temp file."""
    atomic_write_bytes(dest, text.encode(encoding))


@contextmanager
def file_lock(lock_path: Path, timeout: float = 10.0) -> Iterator[None]:
    """Acquire a re-entrant in-process and exclusive OS cross-process lock around lock_path."""
    resolved = lock_path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    lock_key = str(resolved)
    tlock = _get_thread_lock(lock_key)
    deadline = time.monotonic() + timeout

    if not tlock.acquire(timeout=timeout):
        raise TimeoutError(f"Timed out waiting for in-process lock on {resolved}")

    proc_key = (os.getpid(), lock_key)
    acquired_os_lock = False
    fd: int | None = None
    try:
        state = _PROCESS_LOCK_STATE.get(proc_key)
        if state is not None:
            # Same thread/process re-entrant entry: reuse the active OS file descriptor cleanly
            state[0] += 1
        else:
            fd = os.open(lock_key, os.O_CREAT | os.O_RDWR, 0o666)
            while True:
                try:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired_os_lock = True
                    _PROCESS_LOCK_STATE[proc_key] = [1, fd]
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        os.close(fd)
                        fd = None
                        raise TimeoutError(f"Timed out waiting for file lock on {resolved}") from exc
                    time.sleep(0.01)

        yield
    finally:
        try:
            if proc_key in _PROCESS_LOCK_STATE:
                state = _PROCESS_LOCK_STATE[proc_key]
                state[0] -= 1
                if state[0] <= 0:
                    _PROCESS_LOCK_STATE.pop(proc_key, None)
                    held_fd = state[1]
                    try:
                        if os.name == "nt":
                            os.lseek(held_fd, 0, os.SEEK_SET)
                            msvcrt.locking(held_fd, msvcrt.LK_UNLCK, 1)
                        else:
                            fcntl.flock(held_fd, fcntl.LOCK_UN)
                    finally:
                        os.close(held_fd)
            elif fd is not None and not acquired_os_lock:
                os.close(fd)
        finally:
            tlock.release()


@contextmanager
def storage_operation_lock(data_dir: Path, timeout: float = 30.0) -> Iterator[None]:
    """Acquire the shared cross-process coordination lock for UASE storage under data_dir."""
    resolved_data = data_dir.resolve()
    resolved_data.mkdir(parents=True, exist_ok=True)
    with file_lock(resolved_data / ".uase-storage.lock", timeout=timeout):
        yield


@contextmanager
def sqlite_connect(db_path: Path, timeout: float = 30.0) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with explicit timeout, rollback on error, and guaranteed close."""
    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def sqlite_online_backup(src_db: Path, dest_db: Path, timeout: float = 30.0) -> None:
    """Create a consistent SQLite backup using sqlite3.Connection.backup() and atomic replace."""
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = dest_db.with_name(f".{dest_db.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(src_db, timeout=timeout)
        dst_conn = sqlite3.connect(tmp_db, timeout=timeout)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception:
        if dst_conn is not None:
            dst_conn.close()
            dst_conn = None
        if src_conn is not None:
            src_conn.close()
            src_conn = None
        if tmp_db.exists():
            tmp_db.unlink(missing_ok=True)
        raise
    else:
        dst_conn.close()
        src_conn.close()
        replace_with_retry(tmp_db, dest_db)


def sqlite_integrity_ok(db_path: Path, timeout: float = 30.0) -> tuple[bool, str]:
    """Run PRAGMA integrity_check on a SQLite database and return (ok, detail)."""
    if not db_path.is_file():
        return False, f"Database file not found: {db_path}"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(db_path, timeout=timeout)
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        messages = [str(r[0]) for r in rows]
        ok = len(messages) == 1 and messages[0].lower() == "ok"
        return ok, "; ".join(messages) if messages else "empty integrity_check result"
    except sqlite3.DatabaseError as exc:
        return False, str(exc)
    finally:
        if conn is not None:
            conn.close()


def safe_copy_tree(
    src_dir: Path,
    dest_dir: Path,
    *,
    exclude_names: frozenset[str] = EXCLUDED_SEGMENTS,
    exclude_suffixes: frozenset[str] = frozenset(),
    exclude_files: frozenset[str] = frozenset(),
) -> None:
    """Copy regular files from src_dir to dest_dir, skipping symlinks and excluded artifacts."""
    src_root = src_dir.resolve()
    if dest_dir.exists() or dest_dir.is_symlink():
        safe_rmtree_no_follow(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    for item in src_root.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue
        rel_parts = item.relative_to(src_root).parts
        if any(part in exclude_names for part in rel_parts):
            continue
        if item.name in exclude_files or item.suffix.lower() in exclude_suffixes:
            continue
        target = ensure_within_base(dest_dir, dest_dir.joinpath(*rel_parts))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)


def safe_rmtree_no_follow(target_dir: Path) -> None:
    """Remove a directory tree or symlink without following symlinks or junctions outside boundary."""
    if not target_dir.exists() and not target_dir.is_symlink():
        return
    if target_dir.is_symlink():
        target_dir.unlink()
        return
    is_junction = getattr(target_dir, "is_junction", None)
    if callable(is_junction) and is_junction():
        target_dir.unlink()
        return

    for root, dirs, files in os.walk(target_dir, topdown=False, followlinks=False):
        root_path = Path(root)
        for name in files:
            (root_path / name).unlink(missing_ok=True)
        for name in dirs:
            d = root_path / name
            d_is_junction = getattr(d, "is_junction", None)
            if d.is_symlink() or (callable(d_is_junction) and d_is_junction()):
                d.unlink()
            else:
                d.rmdir()

    target_dir.rmdir()


def _validate_live_restored_state(
    *,
    db_path: Path,
    updates_db: Path,
    installs_file: Path,
    check_updates: bool,
    check_installs: bool,
) -> None:
    if db_path.is_file():
        ok, detail = sqlite_integrity_ok(db_path)
        if not ok:
            raise RuntimeError(f"Restored registry.db failed integrity check: {detail}")
    if check_updates and updates_db.is_file():
        ok, detail = sqlite_integrity_ok(updates_db)
        if not ok:
            raise RuntimeError(f"Restored updates.db failed integrity check: {detail}")
    if check_installs and installs_file.is_file():
        parsed = json.loads(installs_file.read_text(encoding="utf-8"))
        if not isinstance(parsed, list) or any(not isinstance(item, dict) for item in parsed):
            raise RuntimeError("Restored installs.json failed JSON array schema check.")


def recover_from_restore_journal(
    *,
    data_dir: Path,
    backups_dir: Path,
    db_path: Path,
    skills_dir: Path,
    journal: dict[str, Any],
) -> None:
    """Idempotently recover pre-restore state from a validated recovery journal and snapshot."""
    raw_recovery = journal.get("recovery_dir")
    if not isinstance(raw_recovery, str) or not raw_recovery.strip():
        raise RuntimeError("Recovery journal missing valid recovery_dir.")
    recovery_dir = ensure_within_base(backups_dir, Path(raw_recovery))
    manifest_path = recovery_dir / "recovery-manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"Recovery manifest missing in {recovery_dir}")

    rec_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(rec_manifest, dict):
        raise RuntimeError(f"Invalid recovery manifest in {recovery_dir}")
    files_meta = rec_manifest.get("files")
    existed_before = rec_manifest.get("existed_before")
    if not isinstance(files_meta, dict) or not isinstance(existed_before, dict):
        raise RuntimeError(f"Malformed recovery manifest fields in {recovery_dir}")

    for rel, meta in files_meta.items():
        rec_file = ensure_within_base(recovery_dir, recovery_dir / rel)
        if not rec_file.is_file() or sha256_bytes(rec_file.read_bytes()) != meta.get("sha256"):
            raise RuntimeError(f"Pre-restore recovery artifact corrupted: {rel}")

    for temp_rel in journal.get("temp_paths", []):
        if not isinstance(temp_rel, str):
            continue
        candidate_path = Path(temp_rel)
        for root in (data_dir, backups_dir):
            try:
                candidate = ensure_within_base(root, candidate_path)
                safe_rmtree_no_follow(candidate)
                break
            except (PathSafetyError, OSError):
                continue

    updates_db = data_dir / "updates.db"
    installs_file = data_dir / "installs.json"

    if existed_before.get("registry.db"):
        sqlite_online_backup(recovery_dir / "registry.db", db_path)
    elif "registry.db" in existed_before and db_path.is_file():
        db_path.unlink()

    if "skills" in existed_before:
        if existed_before["skills"]:
            tmp_skills = data_dir / f".skills.rec.{uuid.uuid4().hex[:6]}"
            displaced: Path | None = None
            safe_copy_tree(
                recovery_dir / "skills",
                tmp_skills,
                exclude_suffixes=BACKUP_EXCLUDED_SUFFIXES,
                exclude_files=BACKUP_EXCLUDED_FILES,
            )
            if skills_dir.exists() or skills_dir.is_symlink():
                displaced = data_dir / f".skills.recold.{uuid.uuid4().hex[:6]}"
                replace_with_retry(skills_dir, displaced)
            replace_with_retry(tmp_skills, skills_dir)
            if displaced and displaced.exists():
                safe_rmtree_no_follow(displaced)
        else:
            safe_rmtree_no_follow(skills_dir)
            skills_dir.mkdir(parents=True, exist_ok=True)

    if "updates.db" in existed_before:
        if existed_before["updates.db"]:
            sqlite_online_backup(recovery_dir / "updates.db", updates_db)
        elif updates_db.is_file():
            updates_db.unlink()

    if "installs.json" in existed_before:
        with file_lock(data_dir / "installs.json.lock"):
            if existed_before["installs.json"]:
                shutil.copy2(recovery_dir / "installs.json", installs_file)
            elif installs_file.is_file():
                installs_file.unlink()

    for snap_sub in ("edits", "installs"):
        key = f"backups/{snap_sub}"
        if key in existed_before:
            live_sub = backups_dir / snap_sub
            if existed_before[key]:
                tmp_sub = backups_dir / f".{snap_sub}.rec.{uuid.uuid4().hex[:6]}"
                safe_copy_tree(
                    recovery_dir / "backups" / snap_sub,
                    tmp_sub,
                    exclude_suffixes=BACKUP_EXCLUDED_SUFFIXES,
                    exclude_files=BACKUP_EXCLUDED_FILES,
                )
                displaced_sub: Path | None = None
                if live_sub.exists() or live_sub.is_symlink():
                    displaced_sub = backups_dir / f".{snap_sub}.recold.{uuid.uuid4().hex[:6]}"
                    replace_with_retry(live_sub, displaced_sub)
                replace_with_retry(tmp_sub, live_sub)
                if displaced_sub and displaced_sub.exists():
                    safe_rmtree_no_follow(displaced_sub)
            elif live_sub.exists():
                safe_rmtree_no_follow(live_sub)

    _validate_live_restored_state(
        db_path=db_path,
        updates_db=updates_db,
        installs_file=installs_file,
        check_updates=("updates.db" in existed_before),
        check_installs=("installs.json" in existed_before),
    )


def recover_interrupted_restore(
    *,
    data_dir: Path,
    backups_dir: Path,
    db_path: Path,
    skills_dir: Path,
) -> bool:
    """Shared recovery gate: detect and idempotently recover an incomplete restore journal before store use."""
    journal_file = data_dir / ".uase-restore-journal.json"
    if not journal_file.is_file():
        return False

    with storage_operation_lock(data_dir):
        if not journal_file.is_file():
            return False
        try:
            journal = json.loads(journal_file.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(
                f"Corrupted restore recovery journal at {journal_file}; manual inspection required: {exc}"
            ) from exc
        if not isinstance(journal, dict):
            raise RuntimeError(f"Invalid restore recovery journal format at {journal_file}.")

        status = journal.get("status")
        if status == "completed":
            journal_file.unlink(missing_ok=True)
            return False
        if status not in {"pending", "recovering"}:
            raise RuntimeError(f"Unexpected restore journal status '{status}' at {journal_file}.")

        journal["status"] = "recovering"
        journal["recovery_started_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        atomic_write_text(journal_file, json.dumps(journal, indent=2))

        recover_from_restore_journal(
            data_dir=data_dir,
            backups_dir=backups_dir,
            db_path=db_path,
            skills_dir=skills_dir,
            journal=journal,
        )
        journal_file.unlink(missing_ok=True)
        return True
