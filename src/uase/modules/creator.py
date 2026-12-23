"""Module 3 — Skills Creator supporting prompt, repo, docs, workflow, and multi-source synthesis."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from uase.adapters.generators import (
    GeneratedSkillDraft,
    GenerationProvider,
    SkillCreationRequest,
    TemplateGenerationProvider,
    normalize_skill_name,
)
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.models import AnalysisReport
from uase.modules.analyzer import analyze_skill_directory
from uase.security.license_check import inspect_skill_license
from uase.security.path_guard import ensure_within_base
from uase.security.scanner import scan_skill_directory

MAX_REFERENCE_EMBED_CHARS = 12_000


@dataclass
class CreationResult:
    """Result of creating and validating a new Skill package."""

    output_dir: Path
    draft: GeneratedSkillDraft
    analysis: AnalysisReport
    consistency_errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        """Return True only when frontmatter, consistency, and static security checks pass."""
        return (
            len(self.consistency_errors) == 0
            and self.analysis.verified_facts.frontmatter_valid
            and len(self.analysis.verified_facts.broken_internal_links) == 0
            and self.analysis.security.passed
        )


def _read_truncated_text(path: Path, max_chars: int = MAX_REFERENCE_EMBED_CHARS) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n... [truncated by UASE Creator for progressive disclosure] ...\n"


def _extract_markdown_steps(markdown_text: str) -> list[str]:
    """Extract concise headings or numbered list steps from documentation."""
    steps: list[str] = []
    for line in markdown_text.splitlines():
        stripped = line.strip()
        if re.match(r"^(?:\d+\.|-)\s+.{6,140}$", stripped):
            cleaned = re.sub(r"^(?:\d+\.|-)\s+", "", stripped)
            if cleaned not in steps:
                steps.append(cleaned)
        elif re.match(r"^#{2,3}\s+.{3,90}$", stripped):
            heading = re.sub(r"^#{2,3}\s+", "", stripped)
            steps.append(f"Handle section: {heading}")
        if len(steps) >= 8:
            break
    return steps


class SkillCreator:
    """Creates standardized, progressive-disclosure Skills from multiple input modalities."""

    def __init__(self, provider: GenerationProvider | None = None) -> None:
        self.provider: GenerationProvider = provider or TemplateGenerationProvider()

    def from_prompt(
        self,
        name: str,
        goal: str,
        triggers: list[str] | None = None,
        output_format: str = "Structured Markdown report or verified workspace artifacts",
        license_id: str | None = "MIT",
        platforms: list[str] | None = None,
    ) -> GeneratedSkillDraft:
        """Create a skill draft directly from a natural-language requirement."""
        if not name.strip():
            raise ValueError("Skill name must not be empty.")
        if not goal.strip():
            raise ValueError("Skill goal must not be empty.")
        req = SkillCreationRequest(
            name=name,
            mode="prompt",
            goal=goal,
            triggers=triggers or [],
            output_format=output_format,
            license=license_id,
            compatible_platforms=platforms or ["agentskills.io", "antigravity"],
        )
        return self.provider.generate(req)

    def from_repository(
        self,
        repo_path: Path,
        name: str | None = None,
        goal: str | None = None,
    ) -> GeneratedSkillDraft:
        """Convert a local repository into a Skill draft without executing any repo scripts."""
        root = repo_path.resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Repository path not found: {root}")

        repo_scan = scan_skill_directory(root)
        license_info = inspect_skill_license(root)
        inferred_license = license_info.spdx_id or license_info.parent_repo_license

        context_sections: dict[str, str] = {}
        extracted_steps: list[str] = []
        deps: list[str] = []

        for readme_name in ("README.md", "readme.md", "README.txt"):
            readme = root / readme_name
            if readme.is_file():
                readme_text = _read_truncated_text(readme)
                context_sections["Repository README"] = readme_text
                extracted_steps.extend(_extract_markdown_steps(readme_text))
                break

        pkg_json = root / "package.json"
        if pkg_json.is_file():
            try:
                pkg = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
                deps.extend(f"npm:{k}" for k in list((pkg.get("dependencies") or {}).keys())[:10])
                scripts = pkg.get("scripts") or {}
                if scripts:
                    context_sections["NPM Scripts"] = "\n".join(
                        f"- `{k}`: `{v}`" for k, v in list(scripts.items())[:12]
                    )
            except (ValueError, TypeError):
                pass

        pyproject = root / "pyproject.toml"
        if pyproject.is_file():
            context_sections["Python Project Config"] = _read_truncated_text(pyproject, 4000)

        warnings: list[str] = []
        if not repo_scan.passed:
            warnings.append(
                f"Source repository flagged by static security scan ({repo_scan.risk_level}); "
                "no scripts were executed and manual review is required."
            )

        resolved_name = name or root.name
        resolved_goal = goal or f"Operate and apply workflows from repository '{root.name}' safely."
        req = SkillCreationRequest(
            name=resolved_name,
            mode="repository",
            goal=resolved_goal,
            triggers=[f"working with {root.name}", f"using {resolved_name}"],
            license=inferred_license,
            context_sections=context_sections,
            extracted_steps=extracted_steps[:8],
            extracted_dependencies=deps,
        )
        draft = self.provider.generate(req)
        draft.warnings.extend(warnings)
        return draft

    def from_documentation(
        self,
        doc_paths: list[Path],
        name: str,
        goal: str,
        triggers: list[str] | None = None,
        license_id: str | None = "MIT",
    ) -> GeneratedSkillDraft:
        """Convert technical documentation files into a progressive-disclosure Skill."""
        if not doc_paths:
            raise ValueError("At least one documentation path is required.")
        if not name.strip():
            raise ValueError("Skill name must not be empty.")
        if not goal.strip():
            raise ValueError("Skill goal must not be empty.")
        context_sections: dict[str, str] = {}
        extracted_steps: list[str] = []

        for doc in doc_paths:
            resolved = doc.resolve()
            if not resolved.is_file():
                raise FileNotFoundError(f"Documentation file not found: {resolved}")
            text = _read_truncated_text(resolved)
            context_sections[resolved.stem] = text
            extracted_steps.extend(_extract_markdown_steps(text))

        req = SkillCreationRequest(
            name=name,
            mode="documentation",
            goal=goal,
            triggers=triggers or [f"consulting {name} documentation"],
            license=license_id,
            context_sections=context_sections,
            extracted_steps=extracted_steps[:8],
        )
        return self.provider.generate(req)

    def from_workflow(
        self,
        workflow_path: Path,
        name: str | None = None,
        goal: str | None = None,
    ) -> GeneratedSkillDraft:
        """Convert a YAML/JSON/Markdown workflow definition into a portable Skill."""
        if name is not None and not name.strip():
            raise ValueError("Skill name must not be empty.")
        if goal is not None and not goal.strip():
            raise ValueError("Skill goal must not be empty.")
        wf = workflow_path.resolve()
        if not wf.is_file():
            raise FileNotFoundError(f"Workflow file not found: {wf}")

        raw = _read_truncated_text(wf)
        steps: list[str] = []
        suffix = wf.suffix.lower()

        if suffix in {".yml", ".yaml"}:
            try:
                parsed = yaml.safe_load(raw)
                if isinstance(parsed, dict):
                    jobs = parsed.get("jobs") or {}
                    if isinstance(jobs, dict):
                        for job_id, job_body in jobs.items():
                            if isinstance(job_body, dict):
                                for step in job_body.get("steps") or []:
                                    if isinstance(step, dict):
                                        label = step.get("name") or step.get("run") or step.get("uses")
                                        if label:
                                            steps.append(f"[{job_id}] {str(label).splitlines()[0]}")
            except yaml.YAMLError:
                pass
        elif suffix == ".json":
            try:
                parsed = json.loads(raw)
                nodes = parsed.get("nodes") if isinstance(parsed, dict) else None
                if isinstance(nodes, list):
                    for node in nodes[:12]:
                        if isinstance(node, dict) and node.get("name"):
                            steps.append(f"Execute node: {node['name']}")
            except ValueError:
                pass
        else:
            steps.extend(_extract_markdown_steps(raw))

        resolved_name = name or wf.stem
        req = SkillCreationRequest(
            name=resolved_name,
            mode="workflow",
            goal=goal or f"Execute the standardized workflow derived from {wf.name}.",
            triggers=[f"running {resolved_name} workflow", f"automating {wf.stem}"],
            context_sections={f"Source Workflow ({wf.name})": raw},
            extracted_steps=steps[:10],
        )
        return self.provider.generate(req)

    def from_multi_source(
        self,
        name: str,
        goal: str,
        repo_paths: list[Path] | None = None,
        doc_paths: list[Path] | None = None,
        workflow_paths: list[Path] | None = None,
        triggers: list[str] | None = None,
        license_id: str | None = None,
    ) -> GeneratedSkillDraft:
        """Synthesize a single Skill from combined repositories, docs, and workflows."""
        context_sections: dict[str, str] = {}
        steps: list[str] = []
        deps: list[str] = []
        warnings: list[str] = []
        inferred_license = license_id

        for repo in repo_paths or []:
            sub = self.from_repository(repo)
            context_sections.update({f"{repo.name}-{k}": v for k, v in sub.references.items()})
            steps.extend(_extract_markdown_steps(sub.skill_md))
            warnings.extend(sub.warnings)
            if not inferred_license:
                lic = inspect_skill_license(repo.resolve())
                inferred_license = lic.spdx_id or lic.parent_repo_license

        for doc in doc_paths or []:
            text = _read_truncated_text(doc.resolve())
            context_sections[f"doc-{doc.stem}"] = text
            steps.extend(_extract_markdown_steps(text))

        for wf in workflow_paths or []:
            sub_wf = self.from_workflow(wf)
            context_sections.update({f"wf-{k}": v for k, v in sub_wf.references.items()})
            steps.extend(_extract_markdown_steps(sub_wf.skill_md))

        dedup_steps: list[str] = []
        for s in steps:
            if s not in dedup_steps:
                dedup_steps.append(s)

        req = SkillCreationRequest(
            name=name,
            mode="multi_source",
            goal=goal,
            triggers=triggers or [f"synthesized workflow for {name}"],
            license=inferred_license or "MIT",
            context_sections=context_sections,
            extracted_steps=dedup_steps[:10],
            extracted_dependencies=deps,
        )
        draft = self.provider.generate(req)
        draft.warnings.extend(warnings)
        return draft

    def export_skill(
        self,
        draft: GeneratedSkillDraft,
        parent_dir: Path,
        overwrite: bool = False,
    ) -> CreationResult:
        """Write a skill draft to disk safely and run consistency + security validation."""
        skill_name = normalize_skill_name(draft.name)
        target_dir = ensure_within_base(parent_dir, parent_dir / skill_name)

        if target_dir.exists():
            if not overwrite:
                raise FileExistsError(
                    f"Target skill directory already exists: {target_dir}. "
                    "Pass overwrite=True or use Module 4 (Editor) with snapshot protection."
                )
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "SKILL.md").write_text(draft.skill_md, encoding="utf-8")

        for bucket, files_map in (
            ("references", draft.references),
            ("assets", draft.assets),
            ("scripts", draft.scripts),
        ):
            if not files_map:
                continue
            bucket_dir = ensure_within_base(target_dir, target_dir / bucket)
            bucket_dir.mkdir(parents=True, exist_ok=True)
            for rel_name, content in files_map.items():
                dest = ensure_within_base(bucket_dir, bucket_dir / rel_name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")

        if draft.evals_json is not None:
            evals_dir = ensure_within_base(target_dir, target_dir / "evals")
            evals_dir.mkdir(parents=True, exist_ok=True)
            (evals_dir / "evals.json").write_text(
                json.dumps(draft.evals_json, indent=2), encoding="utf-8"
            )

        consistency_errors: list[str] = []
        fm = parse_and_validate_frontmatter(draft.skill_md)
        if not fm.valid:
            consistency_errors.extend(fm.errors)
        elif str(fm.data.get("name", "")).strip() != target_dir.name:
            consistency_errors.append(
                f"Folder name '{target_dir.name}' does not match frontmatter name '{fm.data.get('name')}'."
            )

        analysis = analyze_skill_directory(target_dir)
        if analysis.verified_facts.skill_md_lines > 500:
            consistency_errors.append(
                f"SKILL.md exceeds 500-line progressive disclosure target ({analysis.verified_facts.skill_md_lines})."
            )
        if analysis.verified_facts.broken_internal_links:
            consistency_errors.append(
                f"Broken internal links: {', '.join(analysis.verified_facts.broken_internal_links)}"
            )
        if not analysis.security.passed:
            consistency_errors.append(
                f"Security gate flagged {analysis.security.risk_level} risk."
            )

        return CreationResult(
            output_dir=target_dir,
            draft=draft,
            analysis=analysis,
            consistency_errors=consistency_errors,
        )
