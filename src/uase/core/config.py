"""Configuration and cross-platform path resolution for UASE."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def default_project_root() -> Path:
    """Return the UASE project root directory."""
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class UasePaths:
    """Resolved directories and files used by UASE storage."""

    data_dir: Path
    db_path: Path
    skills_dir: Path
    backups_dir: Path
    cache_dir: Path

    @classmethod
    def resolve(cls, data_dir: Path | str | None = None) -> "UasePaths":
        """Resolve UASE storage paths from explicit override, env var, or project root."""
        env_dir = os.environ.get("UASE_DATA_DIR")
        if data_dir is not None:
            base = Path(data_dir).expanduser().resolve()
        elif env_dir:
            base = Path(env_dir).expanduser().resolve()
        else:
            base = default_project_root() / "data"

        return cls(
            data_dir=base,
            db_path=base / "registry.db",
            skills_dir=base / "skills",
            backups_dir=base / "backups",
            cache_dir=base / "cache",
        )

    def ensure_dirs(self) -> None:
        """Create required data directories if missing."""
        for directory in (self.data_dir, self.skills_dir, self.backups_dir, self.cache_dir):
            directory.mkdir(parents=True, exist_ok=True)


def get_antigravity_skill_roots(workspace: Path | None = None) -> dict[str, Path]:
    """Return known Antigravity workspace and global skills directories."""
    home = Path.home()
    ws = (workspace or Path.cwd()).resolve()
    return {
        "workspace": ws / ".agents" / "skills",
        "global": home / ".gemini" / "config" / "skills",
    }
