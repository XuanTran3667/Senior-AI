"""Module 4 — Skills Editor & Improver with diffing, splitting, merging, snapshot, and rollback."""

from __future__ import annotations

import difflib
import json
import re
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from uase.adapters.generators import normalize_skill_name
from uase.core.config import UasePaths
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.hashing import compute_tree_hash_v2
from uase.core.models import AnalysisReport, utc_now_iso
from uase.core.storage import recover_interrupted_restore, storage_operation_lock
from uase.modules.analyzer import analyze_skill_directory
from uase.modules.registry import _safe_copy_tree
from uase.security.path_guard import ensure_within_base


@dataclass
class EditProposal:
    """Actionable improvement suggestion identified for an existing skill."""

    kind: str  # optimize_description | deduplicate | extract_references | split_skill | metadata_enrich
    target: str
    rationale: str


@dataclass
class SkillDiffReport:
    """Structured before/after comparison across two skill directories."""

    before_hash: str
    after_hash: str
    added_files: list[str] = field(default_factory=list)
    removed_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    unified_diffs: dict[str, str] = field(default_factory=dict)


@dataclass
class EditOutcome:
    """Result of an edit/optimize/split/merge operation with snapshot & diff metadata."""

    target_dir: Path
    snapshot_dir: Path | None
    diff: SkillDiffReport | None
    analysis: AnalysisReport
    changes_applied: list[str] = field(default_factory=list)


def _dump_skill_md(frontmatter: dict[str, Any], body: str) -> str:
    """Serialize YAML frontmatter and Markdown body cleanly."""
    yaml_block = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{yaml_block}\n---\n\n{body.strip()}\n"


def _bump_patch_version(version_str: str) -> str:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)$", version_str.strip())
    if not match:
        return "0.1.1"
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    return f"{major}.{minor}.{patch + 1}"


def _deduplicate_markdown_lines(body: str) -> tuple[str, int]:
    """Remove exact duplicate non-empty bullet/paragraph lines while keeping structure intact."""
    seen_bullets: set[str] = set()
    kept: list[str] = []
    removed = 0
    for line in body.splitlines():
        stripped = line.strip()
        is_bullet = bool(re.match(r"^(?:-|\*|\d+\.)\s+", stripped))
        if is_bullet:
            norm = re.sub(r"^(?:-|\*|\d+\.)\s+", "", stripped).lower()
            if norm in seen_bullets:
                removed += 1
                continue
            seen_bullets.add(norm)
        kept.append(line)
    return "\n".join(kept).strip() + "\n", removed


def _split_h2_sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    """Split markdown body into intro text and list of (h2_title, section_content)."""
    lines = body.splitlines()
    intro: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    for line in lines:
        if line.startswith("## "):
            if current_title is not None:
                sections.append((current_title, current_lines))
            current_title = line[3:].strip()
            current_lines = [line]
        elif current_title is None:
            intro.append(line)
        else:
            current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, current_lines))

    return "\n".join(intro).strip(), [(t, "\n".join(ls).strip()) for t, ls in sections]


def diff_skills(before_dir: Path, after_dir: Path) -> SkillDiffReport:
    """Compute file-level and unified text diffs between two skill directories."""
    b_root = before_dir.resolve()
    a_root = after_dir.resolve()

    b_files = {
        p.relative_to(b_root).as_posix(): p
        for p in b_root.rglob("*")
        if p.is_file() and not p.is_symlink() and ".git" not in p.parts
    }
    a_files = {
        p.relative_to(a_root).as_posix(): p
        for p in a_root.rglob("*")
        if p.is_file() and not p.is_symlink() and ".git" not in p.parts
    }

    added = sorted(set(a_files) - set(b_files))
    removed = sorted(set(b_files) - set(a_files))
    modified: list[str] = []
    diffs: dict[str, str] = {}

    for rel in sorted(set(a_files) & set(b_files)):
        b_text = b_files[rel].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        a_text = a_files[rel].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        if b_text != a_text:
            modified.append(rel)
            diffs[rel] = "".join(
                difflib.unified_diff(
                    b_text,
                    a_text,
                    fromfile=f"before/{rel}",
                    tofile=f"after/{rel}",
                )
            )

    return SkillDiffReport(
        before_hash=compute_tree_hash_v2(b_root),
        after_hash=compute_tree_hash_v2(a_root),
        added_files=added,
        removed_files=removed,
        modified_files=modified,
        unified_diffs=diffs,
    )


class SkillEditor:
    """Safe skill optimizer, splitter, and merger with mandatory snapshot & rollback support."""

    def __init__(self, paths: UasePaths | None = None) -> None:
        self.paths = paths or UasePaths.resolve()
        self.paths.ensure_dirs()
        recover_interrupted_restore(
            data_dir=self.paths.data_dir,
            backups_dir=self.paths.backups_dir,
            db_path=self.paths.db_path,
            skills_dir=self.paths.skills_dir,
        )

    def create_snapshot(self, skill_dir: Path) -> Path:
        """Create an immutable pre-edit snapshot with tree hash manifest."""
        src = skill_dir.resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Skill directory not found: {src}")

        with storage_operation_lock(self.paths.data_dir):
            recover_interrupted_restore(
                data_dir=self.paths.data_dir,
                backups_dir=self.paths.backups_dir,
                db_path=self.paths.db_path,
                skills_dir=self.paths.skills_dir,
            )
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            short_id = uuid.uuid4().hex[:6]
            safe_name = normalize_skill_name(src.name)
            snap_dir = ensure_within_base(
                self.paths.backups_dir,
                self.paths.backups_dir / "edits" / safe_name / f"{stamp}-{short_id}",
            )
            content_dir = snap_dir / "skill"
            _safe_copy_tree(src, content_dir)

            manifest = {
                "original_path": str(src),
                "tree_hash_v2": compute_tree_hash_v2(content_dir),
                "created_at": utc_now_iso(),
            }
            (snap_dir / "snapshot-manifest.json").write_text(
                json.dumps(manifest, indent=2), encoding="utf-8"
            )
            return snap_dir

    def rollback(self, snapshot_dir: Path, target_dir: Path | None = None) -> Path:
        """Restore a skill directory to the exact state preserved in snapshot_dir."""
        snap = snapshot_dir.resolve()
        manifest_file = snap / "snapshot-manifest.json"
        content_dir = snap / "skill"
        if not manifest_file.is_file() or not content_dir.is_dir():
            raise ValueError(f"Invalid snapshot directory: {snap}")

        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid snapshot manifest JSON: {manifest_file}") from exc
        if not isinstance(manifest, dict):
            raise ValueError(f"Invalid snapshot manifest format: {manifest_file}")

        expected_hash = manifest.get("tree_hash_v2")
        if not isinstance(expected_hash, str) or not expected_hash.strip():
            raise ValueError(f"Snapshot manifest missing valid tree_hash_v2: {manifest_file}")

        if target_dir is not None:
            dest = target_dir.resolve()
        else:
            raw_original_path = manifest.get("original_path")
            if not isinstance(raw_original_path, str) or not raw_original_path.strip():
                raise ValueError(f"Snapshot manifest missing valid original_path: {manifest_file}")
            dest = Path(raw_original_path).resolve()

        # Verify snapshot payload integrity before mutating or removing dest
        snapshot_hash = compute_tree_hash_v2(content_dir)
        if snapshot_hash != expected_hash:
            raise RuntimeError("Rollback integrity check failed: tree hash mismatch.")

        _safe_copy_tree(content_dir, dest)

        restored_hash = compute_tree_hash_v2(dest)
        if restored_hash != expected_hash:
            raise RuntimeError("Rollback integrity check failed: tree hash mismatch.")
        return dest

    def propose_edits(self, skill_dir: Path) -> list[EditProposal]:
        """Analyze a skill directory and return structured, non-destructive improvement proposals."""
        report = analyze_skill_directory(skill_dir)
        proposals: list[EditProposal] = []
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            return proposals

        raw = skill_md.read_text(encoding="utf-8", errors="replace")
        fm = parse_and_validate_frontmatter(raw)
        desc = str(fm.data.get("description") or "").lower()
        if not any(p in desc for p in ("use when", "when the user", "when asked", "use this skill")):
            proposals.append(
                EditProposal(
                    kind="optimize_description",
                    target="SKILL.md frontmatter.description",
                    rationale="Description lacks explicit trigger phrases ('Use when...'), risking under-triggering.",
                )
            )

        _, removed_count = _deduplicate_markdown_lines(fm.body)
        if removed_count > 0:
            proposals.append(
                EditProposal(
                    kind="deduplicate",
                    target="SKILL.md body",
                    rationale=f"Found {removed_count} duplicate bullet/list instruction(s) that waste context.",
                )
            )

        if report.verified_facts.skill_md_lines > 500:
            proposals.append(
                EditProposal(
                    kind="extract_references",
                    target="SKILL.md -> references/",
                    rationale=f"SKILL.md is {report.verified_facts.skill_md_lines} lines (>500); split sections into references/.",
                )
            )

        meta = fm.data.get("metadata")
        if not isinstance(meta, dict) or "platforms" not in meta:
            proposals.append(
                EditProposal(
                    kind="metadata_enrich",
                    target="SKILL.md frontmatter.metadata",
                    rationale="Missing explicit platform compatibility metadata.",
                )
            )
        return proposals

    def optimize_skill(
        self,
        skill_dir: Path,
        target_platforms: list[str] | None = None,
        bump_version: bool = True,
    ) -> EditOutcome:
        """Snapshot, deduplicate instructions, optimize description triggers, and return diff."""
        root = skill_dir.resolve()
        skill_md = root / "SKILL.md"
        if not skill_md.is_file():
            raise FileNotFoundError(f"SKILL.md not found in {root}")

        snap_dir = self.create_snapshot(root)
        raw = skill_md.read_text(encoding="utf-8", errors="replace")
        fm = parse_and_validate_frontmatter(raw)
        data = dict(fm.data)
        changes: list[str] = []

        desc = str(data.get("description") or "").strip()
        if desc and not any(p in desc.lower() for p in ("use when", "when the user", "use this skill")):
            enriched = f"{desc.rstrip('.')}. Use this skill when the user requests tasks matching {data.get('name', root.name)}."
            data["description"] = enriched[:1024].replace("<", "").replace(">", "")
            changes.append("Added explicit trigger context to frontmatter.description.")

        cleaned_body, removed = _deduplicate_markdown_lines(fm.body)
        if removed > 0:
            changes.append(f"Removed {removed} duplicate instruction line(s).")

        meta = dict(data.get("metadata")) if isinstance(data.get("metadata"), dict) else {}
        if target_platforms:
            meta["platforms"] = ", ".join(target_platforms)
            changes.append(f"Updated metadata.platforms ({meta['platforms']}).")
        if bump_version:
            old_ver = str(meta.get("version") or "0.1.0")
            new_ver = _bump_patch_version(old_ver)
            meta["version"] = new_ver
            changes.append(f"Bumped metadata.version {old_ver} -> {new_ver}.")
        if meta:
            data["metadata"] = meta

        skill_md.write_text(_dump_skill_md(data, cleaned_body), encoding="utf-8")
        diff = diff_skills(snap_dir / "skill", root)
        analysis = analyze_skill_directory(root)
        return EditOutcome(
            target_dir=root,
            snapshot_dir=snap_dir,
            diff=diff,
            analysis=analysis,
            changes_applied=changes,
        )

    def split_skill(
        self,
        skill_dir: Path,
        output_parent_dir: Path | None = None,
        strategy: str = "extract_references",
        min_section_lines: int = 8,
    ) -> list[EditOutcome]:
        """Split a large skill into progressive references/ or separate modular skills."""
        root = skill_dir.resolve()
        skill_md = root / "SKILL.md"
        if not skill_md.is_file():
            raise FileNotFoundError(f"SKILL.md not found in {root}")

        snap_dir = self.create_snapshot(root)
        raw = skill_md.read_text(encoding="utf-8", errors="replace")
        fm = parse_and_validate_frontmatter(raw)
        data = dict(fm.data)
        intro, sections = _split_h2_sections(fm.body)

        if strategy == "extract_references":
            refs_dir = ensure_within_base(root, root / "references")
            refs_dir.mkdir(parents=True, exist_ok=True)
            rebuilt_parts = [intro] if intro else []
            extracted: list[str] = []

            for title, sec_body in sections:
                if len(sec_body.splitlines()) >= min_section_lines:
                    slug = normalize_skill_name(title)
                    ref_file = ensure_within_base(refs_dir, refs_dir / f"{slug}.md")
                    ref_file.write_text(sec_body + "\n", encoding="utf-8")
                    rebuilt_parts.append(f"## {title}\nSee detailed guide in [references/{slug}.md](references/{slug}.md).")
                    extracted.append(f"Extracted section '{title}' -> references/{slug}.md")
                else:
                    rebuilt_parts.append(sec_body)

            skill_md.write_text(_dump_skill_md(data, "\n\n".join(rebuilt_parts)), encoding="utf-8")
            return [
                EditOutcome(
                    target_dir=root,
                    snapshot_dir=snap_dir,
                    diff=diff_skills(snap_dir / "skill", root),
                    analysis=analyze_skill_directory(root),
                    changes_applied=extracted,
                )
            ]

        if strategy == "modular_skills":
            parent = (output_parent_dir or root.parent).resolve()
            base_name = normalize_skill_name(str(data.get("name") or root.name))
            outcomes: list[EditOutcome] = []
            for title, sec_body in sections:
                part_slug = normalize_skill_name(f"{base_name}-{title}")
                part_dir = ensure_within_base(parent, parent / part_slug)
                part_dir.mkdir(parents=True, exist_ok=True)
                part_fm = dict(data)
                part_fm["name"] = part_slug
                part_fm["description"] = f"{title}: modular capability split from {base_name}. Use when handling {title.lower()}."[:1024]
                (part_dir / "SKILL.md").write_text(_dump_skill_md(part_fm, sec_body), encoding="utf-8")
                outcomes.append(
                    EditOutcome(
                        target_dir=part_dir,
                        snapshot_dir=snap_dir,
                        diff=None,
                        analysis=analyze_skill_directory(part_dir),
                        changes_applied=[f"Created modular skill '{part_slug}' from section '{title}'."],
                    )
                )
            return outcomes

        raise ValueError(f"Unsupported split strategy: '{strategy}'")

    def merge_skills(
        self,
        skill_dirs: list[Path],
        output_dir: Path,
        merged_name: str,
        license_id: str | None = None,
    ) -> EditOutcome:
        """Combine multiple compatible skills into a unified output_dir without mutating originals."""
        if len(skill_dirs) < 2:
            raise ValueError("merge_skills requires at least 2 skill directories.")

        resolved_sources = [p.resolve() for p in skill_dirs]
        clean_name = normalize_skill_name(merged_name)
        dest = output_dir.resolve()
        if dest.exists():
            raise FileExistsError(f"Merge output directory already exists: {dest}")
        dest.mkdir(parents=True, exist_ok=True)

        merged_descriptions: list[str] = []
        body_sections: list[str] = [f"# {clean_name.replace('-', ' ').title()}"]
        source_attribution: list[str] = ["# Merged Skill Attribution\n"]
        resolved_license = license_id

        for src in resolved_sources:
            skill_md = src / "SKILL.md"
            if not skill_md.is_file():
                raise FileNotFoundError(f"SKILL.md missing in {src}")
            fm = parse_and_validate_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            src_name = str(fm.data.get("name") or src.name)
            src_desc = str(fm.data.get("description") or "").strip()
            if src_desc:
                merged_descriptions.append(src_desc.rstrip("."))
            if not resolved_license and isinstance(fm.data.get("license"), str):
                resolved_license = fm.data["license"]

            cleaned_body, _ = _deduplicate_markdown_lines(fm.body)
            body_sections.append(f"## Module from {src_name}\n{cleaned_body.strip()}")
            source_attribution.append(f"- `{src_name}` (merged module: `{src.name}`)")

            for bucket in ("references", "scripts", "assets"):
                src_bucket = src / bucket
                if not src_bucket.is_dir():
                    continue
                dest_bucket = ensure_within_base(dest, dest / bucket)
                dest_bucket.mkdir(parents=True, exist_ok=True)
                for item in src_bucket.rglob("*"):
                    if item.is_symlink() or not item.is_file():
                        continue
                    rel = item.relative_to(src_bucket)
                    candidate = ensure_within_base(dest_bucket, dest_bucket / rel)
                    if candidate.exists():
                        prefixed = candidate.with_name(f"{normalize_skill_name(src_name)}_{candidate.name}")
                        candidate = ensure_within_base(dest_bucket, prefixed)
                    candidate.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, candidate)

        refs_dir = ensure_within_base(dest, dest / "references")
        refs_dir.mkdir(parents=True, exist_ok=True)
        (refs_dir / "merged-sources.md").write_text("\n".join(source_attribution) + "\n", encoding="utf-8")

        combined_desc = ". ".join(merged_descriptions)
        combined_desc = f"{combined_desc}. Use when tasks combine {', '.join(s.name for s in resolved_sources)}."
        combined_desc = combined_desc.replace("<", "").replace(">", "")[:1024]

        merged_fm: dict[str, Any] = {
            "name": clean_name,
            "description": combined_desc,
        }
        if resolved_license:
            merged_fm["license"] = resolved_license
        merged_fm["metadata"] = {
            "merged_from": ", ".join(s.name for s in resolved_sources),
            "version": "0.1.0",
        }

        final_body, _ = _deduplicate_markdown_lines("\n\n".join(body_sections))
        (dest / "SKILL.md").write_text(_dump_skill_md(merged_fm, final_body), encoding="utf-8")

        analysis = analyze_skill_directory(dest)
        return EditOutcome(
            target_dir=dest,
            snapshot_dir=None,
            diff=None,
            analysis=analysis,
            changes_applied=[f"Merged {len(resolved_sources)} skills into '{clean_name}'."],
        )
