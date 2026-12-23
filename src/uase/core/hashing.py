"""Deterministic hashing utilities (SHA-256 and skills-sh-tree-v2)."""

from __future__ import annotations

import hashlib
from pathlib import Path

BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tgz",
    ".mp4", ".mov", ".mp3", ".wav", ".woff", ".woff2", ".ttf", ".otf", ".wasm",
    ".parquet", ".arrow", ".pickle", ".pkl", ".npy", ".npz", ".model", ".onnx",
    ".pt", ".pth", ".h5", ".hdf5", ".safetensors",
})

EXCLUDED_SEGMENTS = frozenset({
    ".git", "node_modules", ".next", "dist", "build", "__pycache__", ".venv", "venv",
})


def sha256_bytes(data: bytes) -> str:
    """Return hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def collect_skill_text_files(skill_dir: Path) -> list[tuple[str, bytes]]:
    """Collect regular non-binary files in a skill directory, skipping symlinks and build dirs."""
    root = skill_dir.resolve()
    collected: list[tuple[str, bytes]] = []

    for item in root.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue
        rel_parts = item.relative_to(root).parts
        if any(part in EXCLUDED_SEGMENTS for part in rel_parts):
            continue
        if item.suffix.lower() in BINARY_EXTENSIONS:
            continue
        posix_rel = "/".join(rel_parts)
        collected.append((posix_rel, item.read_bytes()))

    collected.sort(key=lambda pair: pair[0])
    return collected


def compute_tree_hash_v2(skill_dir: Path) -> str:
    """Compute a deterministic SHA-256 tree hash compatible with skills-sh-tree-v2."""
    files = collect_skill_text_files(skill_dir)
    hasher = hashlib.sha256()
    hasher.update(f"skills-sh-tree-v2\n{len(files)}\n".encode("utf-8"))
    for rel_path, content in files:
        path_bytes = rel_path.encode("utf-8")
        hasher.update(f"{len(path_bytes)}\n".encode("utf-8"))
        hasher.update(path_bytes)
        hasher.update(f"{len(content)}\n".encode("utf-8"))
        hasher.update(content)
    return hasher.hexdigest()
