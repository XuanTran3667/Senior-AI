"""Path traversal, zip-slip, and symlink escape guards for Windows and POSIX."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath


class PathSafetyError(ValueError):
    """Raised when a path or archive member attempts traversal or escape."""


WINDOWS_DRIVE_PREFIX = re.compile(r"^[a-zA-Z]:")


def _strip_win_extended_prefix(path: Path) -> Path:
    """Strip Windows '\\\\?\\' extended-length prefix so resolved paths compare reliably."""
    raw = str(path)
    if raw.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + raw[8:])
    if raw.startswith("\\\\?\\"):
        return Path(raw[4:])
    return path


def ensure_within_base(base_dir: Path, target_path: Path) -> Path:
    """Resolve target_path and verify it stays strictly inside base_dir."""
    resolved_base = _strip_win_extended_prefix(base_dir.resolve())
    resolved_target = _strip_win_extended_prefix(target_path.resolve())
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError as exc:
        raise PathSafetyError(
            f"Path '{target_path}' escapes base directory '{base_dir}'."
        ) from exc
    return resolved_target


def validate_archive_member(member_name: str) -> str:
    """Validate an archive entry path against zip-slip and Windows drive escapes."""
    if "\x00" in member_name:
        raise PathSafetyError("Archive member contains null byte.")

    normalized = member_name.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if not normalized or normalized == ".":
        return ""
    if normalized.startswith("/") or WINDOWS_DRIVE_PREFIX.match(normalized):
        raise PathSafetyError(f"Absolute or drive-prefixed archive path blocked: '{member_name}'")

    pure = PurePosixPath(normalized)
    if ".." in pure.parts:
        raise PathSafetyError(f"Parent traversal ('..') blocked in archive path: '{member_name}'")
    return pure.as_posix()


def detect_symlinks(root_dir: Path) -> list[str]:
    """Return relative POSIX paths of any symlinks inside root_dir."""
    root = root_dir.resolve()
    symlinks: list[str] = []
    for entry in root.rglob("*"):
        if entry.is_symlink():
            symlinks.append(entry.relative_to(root).as_posix())
    return sorted(symlinks)
