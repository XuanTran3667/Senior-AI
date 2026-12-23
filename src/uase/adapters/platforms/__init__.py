"""Module 6 (D3.2) — Platform Adapters with capability-honest methods (no fake stubs)."""

from __future__ import annotations

import json
import os
import re
import zipfile
from pathlib import Path

from pydantic import BaseModel, Field

from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.hashing import EXCLUDED_SEGMENTS, compute_tree_hash_v2, sha256_bytes
from uase.modules.compatibility import (
    PLATFORM_SPECS,
    CompatibilityAssessment,
    CompatibilityEngine,
    CompatibilityLevel,
    PlatformSpec,
)
from uase.modules.creator import SkillCreator
from uase.security.path_guard import PathSafetyError, ensure_within_base


class PlatformDetection(BaseModel):
    """Read-only platform detection outcome."""

    platform_id: str
    installed_detected: bool
    evidence_path: str | None = None


class InstallPreview(BaseModel):
    """Dry-run preview listing exact target path and file operations."""

    platform_id: str
    skill_name: str
    scope: str
    target_path: str
    compatibility_level: CompatibilityLevel
    files_to_create: list[str] = Field(default_factory=list)
    files_to_replace: list[str] = Field(default_factory=list)
    would_overwrite_existing: bool = False
    warnings: list[str] = Field(default_factory=list)


class VerificationResult(BaseModel):
    """Post-install or post-package integrity verification."""

    verified: bool
    platform_id: str
    target_path: str
    tree_hash_v2: str | None = None
    missing_files: list[str] = Field(default_factory=list)
    mismatched_files: list[str] = Field(default_factory=list)
    details: str = ""


def _convert_file_to_skill_dir(source_file: Path, staging_dir: Path) -> Path:
    """Convert a .mdc, AGENTS.md, GEMINI.md, or copilot-instructions.md into a valid SKILL.md folder."""
    raw = source_file.read_text(encoding="utf-8", errors="replace")
    skill_name = re.sub(r"[^a-z0-9]+", "-", source_file.stem.lower()).strip("-") or "converted-skill"

    # Extract description if .mdc frontmatter exists
    desc = f"Converted from {source_file.name}. Use when applying rules from {source_file.name}."
    body = raw
    if raw.lstrip().startswith("---"):
        parts = re.split(r"^---\s*$", raw, maxsplit=2, flags=re.MULTILINE)
        if len(parts) == 3:
            body = parts[2].strip()
            for line in parts[1].splitlines():
                if line.strip().lower().startswith("description:"):
                    val = line.split(":", 1)[1].strip().strip("\"'")
                    if val:
                        desc = f"{val.rstrip('.')}. Use when applying {skill_name} guidelines."
                    break

    desc = desc.replace("<", "").replace(">", "")[:1024]
    skill_dir = staging_dir / skill_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = (
        f"---\n"
        f"name: {skill_name}\n"
        f"description: {json.dumps(desc)}\n"
        f"metadata:\n"
        f"  converted_from: {json.dumps(source_file.name)}\n"
        f"---\n\n"
        f"# {skill_name.replace('-', ' ').title()}\n\n"
        f"{body.strip()}\n"
    )
    (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
    return skill_dir


class DirectoryPlatformAdapter:
    """Adapter for platforms that load Skills from project/global filesystem directories."""

    def __init__(self, spec: PlatformSpec, engine: CompatibilityEngine | None = None) -> None:
        if not spec.supports_directory_install:
            raise ValueError(f"Platform '{spec.platform_id}' does not support directory installation.")
        self.spec = spec
        self.platform_id = spec.platform_id
        self.engine = engine or CompatibilityEngine()

    def detect_platform(self, workspace: Path | None = None) -> PlatformDetection:
        """Read-only check whether platform directory markers exist on this machine or workspace."""
        ws = (workspace or Path.cwd()).resolve()
        if self.spec.project_skills_dir:
            proj_skills_dir = ws / self.spec.project_skills_dir
            if proj_skills_dir.is_dir():
                return PlatformDetection(
                    platform_id=self.platform_id,
                    installed_detected=True,
                    evidence_path=str(proj_skills_dir),
                )
            proj_root_part = Path(self.spec.project_skills_dir).parts[0]
            if self.platform_id == "vscode_copilot" or proj_root_part == ".github":
                # .github/ exists on ordinary GitHub repos; require a Copilot-specific marker
                copilot_instructions = ws / ".github" / "copilot-instructions.md"
                if copilot_instructions.is_file():
                    return PlatformDetection(
                        platform_id=self.platform_id,
                        installed_detected=True,
                        evidence_path=str(copilot_instructions),
                    )
            else:
                proj_root = ws / proj_root_part
                if proj_root.exists():
                    return PlatformDetection(
                        platform_id=self.platform_id,
                        installed_detected=True,
                        evidence_path=str(proj_root),
                    )
        if self.spec.global_detect_dir:
            global_marker = Path.home() / self.spec.global_detect_dir
            if global_marker.exists():
                return PlatformDetection(
                    platform_id=self.platform_id,
                    installed_detected=True,
                    evidence_path=str(global_marker),
                )
        return PlatformDetection(platform_id=self.platform_id, installed_detected=False)

    def validate_compatibility(self, source_path: Path) -> CompatibilityAssessment:
        """Validate source skill/resource against this platform's documented spec."""
        return self.engine.assess(source_path, self.platform_id)

    def resolve_install_target(
        self,
        skill_name: str,
        scope: str = "project",
        workspace: Path | None = None,
        home_dir: Path | None = None,
    ) -> Path:
        """Resolve canonical target skill directory without creating or modifying files."""
        clean_name = re.sub(r"[^a-z0-9-]", "-", skill_name.lower()).strip("-")
        if not clean_name:
            raise ValueError("Resolved skill name must not be empty.")

        if scope == "project":
            if not self.spec.project_skills_dir:
                raise ValueError(f"Platform '{self.platform_id}' has no project skills directory.")
            base = (workspace or Path.cwd()).resolve() / self.spec.project_skills_dir
            return ensure_within_base(base, base / clean_name)

        if scope == "global":
            if not self.spec.global_skills_dir:
                raise ValueError(f"Platform '{self.platform_id}' has no global skills directory.")
            home = (home_dir or Path.home()).resolve()
            base = home / self.spec.global_skills_dir
            return ensure_within_base(base, base / clean_name)

        raise ValueError(f"Invalid scope '{scope}': expected 'project' or 'global'.")

    def transform_skill(self, source_path: Path, staging_dir: Path) -> Path:
        """Prepare/convert source_path into a platform-compliant skill directory inside staging_dir."""
        src = source_path.resolve()
        staging = staging_dir.resolve()
        staging.mkdir(parents=True, exist_ok=True)

        if src.is_file():
            return _convert_file_to_skill_dir(src, staging)

        skill_md = src / "SKILL.md"
        if not skill_md.is_file():
            # Try converting known instruction files inside a directory
            for rel in ("AGENTS.md", "GEMINI.md", "CLAUDE.md"):
                cand = src / rel
                if cand.is_file():
                    return _convert_file_to_skill_dir(cand, staging)
            # Fall back to repository creator (read-only)
            creator = SkillCreator()
            draft = creator.from_repository(src)
            return creator.export_skill(draft, staging, overwrite=True).output_dir

        raw = skill_md.read_text(encoding="utf-8", errors="replace")
        fm = parse_and_validate_frontmatter(raw)
        skill_name = str(fm.data.get("name") or src.name).strip()
        out_dir = ensure_within_base(staging, staging / skill_name)
        out_dir.mkdir(parents=True, exist_ok=True)

        for item in src.rglob("*"):
            if item.is_symlink() or not item.is_file():
                continue
            rel_parts = item.relative_to(src).parts
            if any(part in EXCLUDED_SEGMENTS or part == "evals" for part in rel_parts):
                continue
            dest = ensure_within_base(out_dir, out_dir.joinpath(*rel_parts))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(item.read_bytes())

        return out_dir

    def preview_install(
        self,
        staged_skill_dir: Path,
        target_dir: Path,
        scope: str,
        assessment: CompatibilityAssessment,
    ) -> InstallPreview:
        """Compute exact files to create/replace without touching target_dir."""
        staged = staged_skill_dir.resolve()
        target = target_dir.resolve()

        src_files = sorted(
            p.relative_to(staged).as_posix()
            for p in staged.rglob("*")
            if p.is_file() and not p.is_symlink()
        )
        to_create: list[str] = []
        to_replace: list[str] = []
        for rel in src_files:
            if (target / rel).exists():
                to_replace.append(rel)
            else:
                to_create.append(rel)

        return InstallPreview(
            platform_id=self.platform_id,
            skill_name=staged.name,
            scope=scope,
            target_path=str(target),
            compatibility_level=assessment.level,
            files_to_create=to_create,
            files_to_replace=to_replace,
            would_overwrite_existing=target.exists(),
            warnings=list(assessment.warnings),
        )

    def verify_installation(self, target_dir: Path) -> VerificationResult:
        """Verify installed skill folder against .uase-install-manifest.json, managed hashes, and SKILL.md."""
        target = target_dir.resolve()
        if not target.is_dir():
            return VerificationResult(
                verified=False,
                platform_id=self.platform_id,
                target_path=str(target),
                details="Target directory does not exist.",
            )

        manifest_file = target / ".uase-install-manifest.json"
        if not manifest_file.is_file():
            return VerificationResult(
                verified=False,
                platform_id=self.platform_id,
                target_path=str(target),
                details="Missing .uase-install-manifest.json.",
            )

        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return VerificationResult(
                verified=False,
                platform_id=self.platform_id,
                target_path=str(target),
                details=f"Corrupted .uase-install-manifest.json: {exc}",
            )
        if not isinstance(manifest, dict) or manifest.get("managed_by") != "uase":
            return VerificationResult(
                verified=False,
                platform_id=self.platform_id,
                target_path=str(target),
                details="Invalid .uase-install-manifest.json format or managed_by marker.",
            )
        manifest_platform = manifest.get("platform_id")
        if manifest_platform and manifest_platform != self.platform_id:
            return VerificationResult(
                verified=False,
                platform_id=self.platform_id,
                target_path=str(target),
                details=f"Platform mismatch: manifest declares '{manifest_platform}', expected '{self.platform_id}'.",
            )

        raw_managed = manifest.get("managed_files", [])
        managed_files = [str(rel) for rel in raw_managed] if isinstance(raw_managed, list) else []
        missing: list[str] = []
        mismatched: list[str] = []

        for rel in managed_files:
            try:
                candidate = ensure_within_base(target, target / rel)
            except PathSafetyError:
                missing.append(rel)
                continue
            if not candidate.is_file():
                missing.append(rel)

        raw_hashes = manifest.get("managed_file_hashes")
        if isinstance(raw_hashes, dict):
            for rel, expected_sha in raw_hashes.items():
                rel_str = str(rel)
                try:
                    candidate = ensure_within_base(target, target / rel_str)
                except PathSafetyError:
                    if rel_str not in missing:
                        missing.append(rel_str)
                    continue
                if not candidate.is_file():
                    if rel_str not in missing:
                        missing.append(rel_str)
                    continue
                if sha256_bytes(candidate.read_bytes()) != expected_sha:
                    mismatched.append(rel_str)

        current_hash = compute_tree_hash_v2(target)
        has_skill_md = (target / "SKILL.md").is_file()
        ok = len(missing) == 0 and len(mismatched) == 0 and has_skill_md
        if ok:
            details = "Verified all UASE-managed files and content hashes."
        else:
            parts: list[str] = []
            if missing:
                parts.append(f"Missing files: {missing}")
            if mismatched:
                parts.append(f"Hash mismatched files: {mismatched}")
            if not has_skill_md:
                parts.append("Missing SKILL.md")
            details = "; ".join(parts)

        return VerificationResult(
            verified=ok,
            platform_id=self.platform_id,
            target_path=str(target),
            tree_hash_v2=current_hash,
            missing_files=missing,
            mismatched_files=mismatched,
            details=details,
        )


class ClaudeAiPackageAdapter:
    """Adapter for Claude.ai producing distributable .skill zip packages (no fake directory install)."""

    def __init__(self, engine: CompatibilityEngine | None = None) -> None:
        self.spec = PLATFORM_SPECS["claude_ai"]
        self.platform_id = "claude_ai"
        self.engine = engine or CompatibilityEngine()

    def detect_platform(self) -> PlatformDetection:
        """Claude.ai is a cloud web/API target with no local directory installation marker."""
        return PlatformDetection(platform_id=self.platform_id, installed_detected=False)

    def validate_compatibility(self, source_path: Path) -> CompatibilityAssessment:
        """Validate source skill for .skill packaging."""
        return self.engine.assess(source_path, self.platform_id)

    def transform_skill(self, source_path: Path, output_dir: Path) -> Path:
        """Package a validated skill directory into `<skill-name>.skill` zip archive."""
        src = source_path.resolve()
        skill_md = src / "SKILL.md"
        if not skill_md.is_file():
            raise FileNotFoundError(f"SKILL.md not found in {src}")
        fm = parse_and_validate_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
        if not fm.valid:
            raise ValueError(f"Invalid SKILL.md frontmatter: {fm.errors}")

        skill_name = str(fm.data["name"]).strip()
        out_dir = output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        archive_path = ensure_within_base(out_dir, out_dir / f"{skill_name}.skill")

        tmp_archive = archive_path.with_suffix(".skill.tmp")
        with zipfile.ZipFile(tmp_archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(src.rglob("*")):
                if item.is_symlink() or not item.is_file():
                    continue
                rel_parts = item.relative_to(src).parts
                if any(part in EXCLUDED_SEGMENTS or part == "evals" for part in rel_parts):
                    continue
                if item.name == ".DS_Store" or item.suffix == ".pyc":
                    continue
                arcname = f"{skill_name}/{'/'.join(rel_parts)}"
                zf.write(item, arcname)
        os.replace(tmp_archive, archive_path)
        return archive_path

    def preview_install(self, source_path: Path, output_dir: Path) -> InstallPreview:
        """Preview files that will be packaged into the .skill archive."""
        src = source_path.resolve()
        assessment = self.validate_compatibility(src)
        files = [
            p.relative_to(src).as_posix()
            for p in sorted(src.rglob("*"))
            if p.is_file()
            and not p.is_symlink()
            and not any(part in EXCLUDED_SEGMENTS or part == "evals" for part in p.relative_to(src).parts)
        ]
        target_zip = output_dir.resolve() / f"{src.name}.skill"
        return InstallPreview(
            platform_id=self.platform_id,
            skill_name=src.name,
            scope="package",
            target_path=str(target_zip),
            compatibility_level=assessment.level,
            files_to_create=files,
            would_overwrite_existing=target_zip.exists(),
            warnings=assessment.warnings,
        )

    def verify_installation(self, package_path: Path) -> VerificationResult:
        """Verify generated .skill zip archive structure without extracting."""
        pkg = package_path.resolve()
        if not pkg.is_file():
            return VerificationResult(
                verified=False,
                platform_id=self.platform_id,
                target_path=str(pkg),
                details="Package file not found.",
            )
        with zipfile.ZipFile(pkg, "r") as zf:
            names = zf.namelist()
        has_skill_md = any(n.endswith("/SKILL.md") for n in names)
        return VerificationResult(
            verified=has_skill_md,
            platform_id=self.platform_id,
            target_path=str(pkg),
            details=f"Verified .skill archive ({len(names)} entries, has_skill_md={has_skill_md}).",
        )


def get_platform_adapter(platform_id: str) -> DirectoryPlatformAdapter | ClaudeAiPackageAdapter:
    """Instantiate the appropriate capability-honest adapter for a platform ID."""
    if platform_id == "claude_ai":
        return ClaudeAiPackageAdapter()
    spec = PLATFORM_SPECS.get(platform_id)
    if spec is None:
        raise KeyError(f"Unknown platform '{platform_id}'.")
    return DirectoryPlatformAdapter(spec)


def detect_antigravity_workspace(start_dir: Path | None = None) -> dict[str, str | bool | None]:
    """Detect Antigravity workspace customization root (.agents, .agent, _agents, _agent) up to .git."""
    current = (start_dir or Path.cwd()).resolve()
    candidates = (".agents", ".agent", "_agents", "_agent")

    for directory in [current, *current.parents]:
        for marker in candidates:
            candidate = directory / marker
            if candidate.is_dir():
                return {
                    "detected": True,
                    "workspace_root": str(directory),
                    "customization_dir": str(candidate),
                    "skills_dir": str(candidate / "skills"),
                    "marker": marker,
                }
        if (directory / ".git").exists():
            return {
                "detected": False,
                "workspace_root": str(directory),
                "customization_dir": None,
                "skills_dir": str(directory / ".agents" / "skills"),
                "marker": None,
            }

    return {
        "detected": False,
        "workspace_root": str(current),
        "customization_dir": None,
        "skills_dir": str(current / ".agents" / "skills"),
        "marker": None,
    }
