"""Module 2 — Skills Analyzer separating verified facts, heuristic assessments, and unverified claims."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.hashing import compute_tree_hash_v2
from uase.core.models import (
    AnalysisReport,
    ResourceKind,
    SubjectiveAssessment,
    VerifiedSkillFacts,
)
from uase.security.license_check import inspect_skill_license
from uase.security.path_guard import PathSafetyError, ensure_within_base
from uase.security.scanner import scan_skill_directory

MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")
REL_RESOURCE_RE = re.compile(r"\b((?:scripts|references|assets|resources|examples|agents)/[A-Za-z0-9_./-]+)")
PY_IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+([a-zA-Z0-9_]+)", re.MULTILINE)
HARDCODED_HOME_RE = re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/|/home/)[^\s\"'`]+")

KNOWN_DIRS = ("scripts", "references", "assets", "resources", "examples", "agents", "evals")


def _extract_internal_links(body: str, skill_dir: Path) -> tuple[list[str], list[str]]:
    """Extract relative file links from SKILL.md and identify broken targets."""
    candidates: list[str] = []
    for raw_target in MARKDOWN_LINK_RE.findall(body):
        if raw_target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        candidates.append(raw_target.lstrip("./"))
    for rel_ref in REL_RESOURCE_RE.findall(body):
        if rel_ref not in candidates:
            candidates.append(rel_ref)

    broken: list[str] = []
    for rel in candidates:
        try:
            target = ensure_within_base(skill_dir, skill_dir / rel)
        except PathSafetyError:
            broken.append(rel)
            continue
        if not target.exists():
            broken.append(rel)
    return candidates, broken


def _detect_external_dependencies(skill_dir: Path, body: str) -> list[str]:
    """Detect declared or statically referenced third-party dependencies."""
    deps: set[str] = set()
    pkg_json = skill_dir / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
            for section in ("dependencies", "devDependencies"):
                for name in (data.get(section) or {}):
                    deps.add(f"npm:{name}")
        except (ValueError, TypeError):
            deps.add("npm:package.json(unparsed)")

    req_txt = skill_dir / "requirements.txt"
    if req_txt.is_file():
        for line in req_txt.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = line.strip().split("#")[0].strip()
            if clean:
                deps.add(f"pypi:{re.split(r'[<>=!~]', clean)[0].strip()}")

    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    for py_file in skill_dir.rglob("*.py"):
        if py_file.is_symlink() or not py_file.is_file():
            continue
        text = py_file.read_text(encoding="utf-8", errors="replace")
        for mod in PY_IMPORT_RE.findall(text):
            if mod not in stdlib and mod not in {"scripts", "uase"}:
                deps.add(f"python:{mod}")

    for cli in ("npx ", "npm ", "pnpm ", "uv ", "docker ", "git ", "gh ", "claude "):
        if cli in body:
            deps.add(f"cli:{cli.strip()}")

    return sorted(deps)


def _infer_required_permissions(body: str, skill_dir: Path, allowed_tools: list[str]) -> list[str]:
    """Infer coarse-grained permissions required by instructions or bundled scripts."""
    perms: set[str] = set()
    joined = body.lower()
    if (skill_dir / "scripts").is_dir() or any(t.lower() in {"bash", "shell", "terminal"} for t in allowed_tools):
        perms.add("shell_execution")
    if "http://" in joined or "https://" in joined or "fetch" in joined or "api" in joined:
        perms.add("network_access")
    if "write" in joined or "edit" in joined or "save" in joined or "mkdir" in joined:
        perms.add("filesystem_write")
    if allowed_tools:
        perms.add(f"declared_tools:{','.join(allowed_tools)}")
    return sorted(perms)


def analyze_skill_directory(skill_dir: Path, source_label: str | None = None) -> AnalysisReport:
    """Analyze a local skill directory, strictly separating facts from heuristic assessments."""
    root = skill_dir.resolve()
    skill_md = root / "SKILL.md"
    has_skill_md = skill_md.is_file()

    all_files = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and not p.is_symlink() and ".git" not in p.parts
    )
    dirs_present = [d for d in KNOWN_DIRS if (root / d).is_dir()]

    fm_valid = False
    fm_errors: list[str] = []
    fm_data: dict = {}
    body = ""
    lines_count = 0

    if has_skill_md:
        raw_text = skill_md.read_text(encoding="utf-8", errors="replace")
        lines_count = len(raw_text.splitlines())
        fm_res = parse_and_validate_frontmatter(raw_text)
        fm_valid = fm_res.valid
        fm_errors = fm_res.errors
        fm_data = fm_res.data
        body = fm_res.body
    else:
        fm_errors = ["SKILL.md file not found at directory root."]

    raw_allowed = fm_data.get("allowed-tools")
    if isinstance(raw_allowed, str):
        allowed_tools = [t for t in raw_allowed.split() if t]
    elif isinstance(raw_allowed, list):
        allowed_tools = [str(t) for t in raw_allowed]
    else:
        allowed_tools = []

    fm_license = fm_data.get("license") if isinstance(fm_data.get("license"), str) else None
    license_info = inspect_skill_license(root, frontmatter_license=fm_license)
    internal_links, broken_links = _extract_internal_links(body, root) if has_skill_md else ([], [])
    ext_deps = _detect_external_dependencies(root, body)
    req_perms = _infer_required_permissions(body, root, allowed_tools)
    tree_hash = compute_tree_hash_v2(root)
    security = scan_skill_directory(root, allowed_tools=allowed_tools)

    facts = VerifiedSkillFacts(
        has_skill_md=has_skill_md,
        frontmatter_valid=fm_valid,
        frontmatter_errors=fm_errors,
        frontmatter_data=fm_data,
        skill_md_lines=lines_count,
        directories_present=dirs_present,
        files=all_files,
        internal_links=internal_links,
        broken_internal_links=broken_links,
        declared_license=license_info.spdx_id,
        license_status=license_info.status,
        parent_repo_license=license_info.parent_repo_license,
        parent_repo_license_source=license_info.parent_repo_source,
        license_scope=license_info.scope,
        declared_allowed_tools=allowed_tools,
        external_dependencies=ext_deps,
        required_permissions=req_perms,
        tree_hash_v2=tree_hash,
    )

    assessments, unverified = _compute_assessments(facts, body, security.passed)
    skill_name = str(fm_data.get("name") or root.name)
    resource_kind = ResourceKind.NATIVE_SKILL if has_skill_md else ResourceKind.CONVERTIBLE_REPO

    return AnalysisReport(
        skill_name=skill_name,
        source_path_or_url=source_label or str(root),
        resource_kind=resource_kind,
        verified_facts=facts,
        assessments=assessments,
        unverified_claims=unverified,
        security=security,
    )


def _compute_assessments(
    facts: VerifiedSkillFacts,
    body: str,
    security_passed: bool,
) -> tuple[SubjectiveAssessment, list[str]]:
    """Produce transparent heuristic quality scores and list unverified runtime aspects."""
    suggestions: list[str] = []
    rationale: list[str] = []

    clarity = 2.0
    desc = str(facts.frontmatter_data.get("description") or "").lower()
    if any(phrase in desc for phrase in ("use when", "when the user", "when asked", "use this skill")):
        clarity += 2.5
        rationale.append("Description specifies clear activation triggers.")
    else:
        suggestions.append("Add explicit 'Use when...' trigger conditions to SKILL.md description.")

    if "## " in body or "# " in body:
        clarity += 2.0
    else:
        suggestions.append("Structure SKILL.md body with clear Markdown section headings.")

    if re.search(r"(?:^\d+\.|^- )", body, re.MULTILINE):
        clarity += 2.0
    else:
        suggestions.append("Include numbered step-by-step procedures or concrete checklist items.")

    if "example" in body.lower() or "```" in body:
        clarity += 1.5
    else:
        suggestions.append("Add concrete input/output or command examples.")

    reusability = 6.0
    if HARDCODED_HOME_RE.search(body):
        reusability -= 2.5
        suggestions.append("Replace hardcoded local user home paths with relative paths or placeholders.")
        rationale.append("Detected hardcoded user-specific paths reducing portability.")
    if facts.directories_present:
        reusability += 2.0
        rationale.append(f"Modular resource folders present: {', '.join(facts.directories_present)}.")
    if facts.declared_license:
        reusability += 1.0
    elif facts.parent_repo_license:
        reusability += 0.5
        suggestions.append(
            f"Skill inherits {facts.parent_repo_license} from parent repository; declare 'license: {facts.parent_repo_license}' in SKILL.md frontmatter for standalone portability."
        )
    else:
        suggestions.append("Declare an explicit SPDX license in frontmatter or LICENSE file.")

    progressive_ok = facts.skill_md_lines <= 500
    if not progressive_ok:
        suggestions.append(
            f"SKILL.md is {facts.skill_md_lines} lines (>500); move bulky details into references/."
        )

    tech = 3.0
    if facts.frontmatter_valid:
        tech += 2.5
    else:
        suggestions.append("Fix YAML frontmatter validation errors.")
    if not facts.broken_internal_links:
        tech += 1.5
    else:
        suggestions.append(f"Fix broken internal references: {', '.join(facts.broken_internal_links)}")
    if progressive_ok:
        tech += 1.0
    if security_passed:
        tech += 2.0
    else:
        suggestions.append("Resolve static security findings before installing or executing.")

    compat_notes = {
        "antigravity": "Compatible" if facts.frontmatter_valid else "Needs frontmatter fix",
        "claude_code": "Compatible" if facts.frontmatter_valid else "Needs frontmatter fix",
        "cursor": "Compatible (SKILL.md standard)" if facts.frontmatter_valid else "Needs frontmatter fix",
        "claude_ai": "Packagable to .skill" if facts.frontmatter_valid else "Invalid frontmatter",
    }
    if facts.declared_allowed_tools:
        compat_notes["antigravity"] += " (note: experimental 'allowed-tools' may not be enforced on all clients)"

    unverified = [
        "Functional task accuracy not verified by static analysis (requires Module 5 behavioral evals).",
        "Trigger precision/recall against real user prompts not verified.",
    ]
    if facts.external_dependencies:
        unverified.append(
            f"External dependencies ({', '.join(facts.external_dependencies[:5])}) not runtime-tested."
        )

    return (
        SubjectiveAssessment(
            instruction_clarity_score=round(min(10.0, max(0.0, clarity)), 1),
            reusability_score=round(min(10.0, max(0.0, reusability)), 1),
            technical_quality_score=round(min(10.0, max(0.0, tech)), 1),
            progressive_disclosure_ok=progressive_ok,
            compatibility_notes=compat_notes,
            improvement_suggestions=suggestions,
            rationale=rationale,
        ),
        unverified,
    )
