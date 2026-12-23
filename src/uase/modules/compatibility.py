"""Module 6 (D3.1) — Official Platform Compatibility Matrix & Assessment Engine."""

from __future__ import annotations

from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field

from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.models import ResourceKind
from uase.modules.analyzer import analyze_skill_directory


class CompatibilityLevel(str, Enum):
    """Strict 5-level platform compatibility classification."""

    NATIVE_SUPPORTED = "native_supported"
    SUPPORTED_WITH_CONVERSION = "supported_with_conversion"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class PlatformSpec(BaseModel):
    """Documented platform specification grounded in official docs."""

    platform_id: str
    display_name: str
    doc_reference: str
    supported_formats: list[str]
    required_files: list[str]
    dir_structure: list[str]
    project_skills_dir: str | None = None
    global_skills_dir: str | None = None  # Relative to user home; None when not directory-based
    global_detect_dir: str | None = None  # Relative to user home for read-only detection
    discovery_mechanism: str
    supports_allowed_tools: bool = False
    supports_directory_install: bool = True
    unsupported_features: list[str] = Field(default_factory=list)
    conflict_rule: str
    update_uninstall_notes: str


class ConversionReviewReport(BaseModel):
    """Semantic review report produced when converting rules/instructions/workflows into Skills."""

    source_path: str
    source_classification: str  # rule | instruction | workflow | native_skill | unknown
    target_classification: str = "skill"
    needs_review: bool = False
    scope_changes: list[str] = Field(default_factory=list)
    diff_summary: str = ""


class CompatibilityAssessment(BaseModel):
    """Compatibility evaluation result for one resource against one platform."""

    platform_id: str
    display_name: str
    level: CompatibilityLevel
    resource_kind: ResourceKind
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    conversion_required: bool = False
    conversion_review: ConversionReviewReport | None = None
    target_format: str = "SKILL.md"
    verified_against_docs: bool = True


class CompatibilityMatrix(BaseModel):
    """Full matrix of compatibility assessments for a resource across known platforms."""

    resource_name: str
    source_path: str
    assessments: dict[str, CompatibilityAssessment] = Field(default_factory=dict)


PLATFORM_SPECS: dict[str, PlatformSpec] = {
    "antigravity": PlatformSpec(
        platform_id="antigravity",
        display_name="Antigravity (App & IDE Shared Workspace)",
        doc_reference="https://antigravity.google/docs/skills & /docs/customization-discovery",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "resources/", "examples/"],
        project_skills_dir=".agents/skills",
        global_skills_dir=".gemini/config/skills",
        global_detect_dir=".gemini/antigravity",
        discovery_mechanism=(
            "Progressive disclosure (name + description in 20K customization budget; "
            "autonomous semantic activation or /<skill-name> slash command)."
        ),
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "allowed-tools enforcement not documented in Antigravity docs",
            "~/.agents/skills is NOT read globally outside a workspace",
            "Preloaded SKILL.md body truncated past 24,000 bytes; 800-line / 45 KiB read ceiling",
        ],
        conflict_rule="Workspace (.agents/skills) > Declared JSON > Global (~/.gemini/config/skills) > Built-in.",
        update_uninstall_notes="Folder-based management; safe removal requires tracking UASE-managed files.",
    ),
    "antigravity_app": PlatformSpec(
        platform_id="antigravity_app",
        display_name="Antigravity App (2.0 Desktop)",
        doc_reference="https://antigravity.google/docs/skills#antigravity-app & /docs/customization-discovery",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "resources/", "examples/"],
        project_skills_dir=".agents/skills",
        global_skills_dir=".gemini/config/skills",
        global_detect_dir=".gemini/antigravity",
        discovery_mechanism="Autonomous matching + /<skill-name> in message box; inspects Customizations sidebar.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "Does NOT read CLI-only paths (~/.gemini/antigravity-cli/skills or ~/.gemini/skills)",
            "Does NOT read legacy IDE path (~/.gemini/antigravity/skills)",
            "Preloaded SKILL.md body limit 24,000 bytes",
        ],
        conflict_rule="Workspace (.agents/skills + parent dirs to repo root) > Global (~/.gemini/config/skills) > Built-in.",
        update_uninstall_notes="Folder-based; also supports remote GitHub .agents/skills in cloud sessions.",
    ),
    "antigravity_ide": PlatformSpec(
        platform_id="antigravity_ide",
        display_name="Antigravity IDE",
        doc_reference="https://antigravity.google/docs/skills#antigravity-ide",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "resources/", "examples/"],
        project_skills_dir=".agents/skills",
        global_skills_dir=".gemini/config/skills",
        global_detect_dir=".gemini/antigravity",
        discovery_mechanism="Sidebar Chat + Agent Mode; Customizations menu in agent side panel.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "Does NOT read ~/.gemini/antigravity-cli/skills",
            "Supports legacy ~/.gemini/antigravity/skills globally (unlike App/CLI)",
        ],
        conflict_rule="Workspace (.agents/skills) > Global (~/.gemini/config/skills or legacy ~/.gemini/antigravity/skills).",
        update_uninstall_notes="Folder-based management inside workspace or global config.",
    ),
    "antigravity_cli": PlatformSpec(
        platform_id="antigravity_cli",
        display_name="Antigravity CLI (agy)",
        doc_reference="https://antigravity.google/docs/skills#antigravity-cli & /docs/customization-discovery",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "resources/", "examples/"],
        project_skills_dir=".agents/skills",
        global_skills_dir=".gemini/config/skills",
        global_detect_dir=".gemini/antigravity-cli",
        discovery_mechanism="Auto-converts every skill into /<skill-name> slash command; `/skills reload` refreshes live TUI.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "CLI-only extra global paths (~/.gemini/antigravity-cli/skills, ~/.gemini/skills) are NOT read by Antigravity App",
            "Settings live in ~/.gemini/antigravity-cli/settings.json",
        ],
        conflict_rule="Workspace (.agents/skills + --add-dir) > Global (~/.gemini/config/skills, antigravity-cli/skills, ~/.gemini/skills).",
        update_uninstall_notes="Folder-based or `agy plugin install/list`.",
    ),
    "claude_code": PlatformSpec(
        platform_id="claude_code",
        display_name="Claude Code",
        doc_reference="code.claude.com / docs.anthropic.com Skills & allowed-tools docs",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=".claude/skills",
        global_skills_dir=".claude/skills",
        global_detect_dir=".claude",
        discovery_mechanism="Progressive disclosure + /skill-name invocation; supports allowed-tools per turn.",
        supports_allowed_tools=True,
        supports_directory_install=True,
        unsupported_features=[
            "allowed-tools does not override global system security policies",
        ],
        conflict_rule="Project (.claude/skills) takes precedence over Global (~/.claude/skills).",
        update_uninstall_notes="Direct folder management inside .claude/skills/<name>.",
    ),
    "claude_ai": PlatformSpec(
        platform_id="claude_ai",
        display_name="Claude.ai",
        doc_reference="anthropics/skills README.md & package_skill.py",
        supported_formats=[".skill (zip archive containing <name>/SKILL.md)"],
        required_files=["SKILL.md"],
        dir_structure=["<name>/SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=None,
        global_skills_dir=None,
        global_detect_dir=None,
        discovery_mechanism="Manual Web UI upload or Skills API upload via .skill zip archive.",
        supports_allowed_tools=False,
        supports_directory_install=False,
        unsupported_features=[
            "No local filesystem directory install/uninstall",
            "evals/, __pycache__/, node_modules/ excluded from .skill package",
        ],
        conflict_rule="Managed per user account in Claude.ai UI / API.",
        update_uninstall_notes="Re-upload updated .skill archive via Web UI or API.",
    ),
    "cursor": PlatformSpec(
        platform_id="cursor",
        display_name="Cursor",
        doc_reference="cursor.com/docs Rules & Agent Skills (v2.4+)",
        supported_formats=["SKILL.md", ".cursor/rules/*.mdc (conversion needed for Skill use)"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=".cursor/skills",
        global_skills_dir=".cursor/skills",
        global_detect_dir=".cursor",
        discovery_mechanism="Progressive disclosure via .cursor/skills/, .agents/skills/, or /skill-name.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "Plain .md files inside .cursor/rules/ without .mdc frontmatter are ignored",
            "Claude-specific allowed-tools specifiers are not natively standardized",
        ],
        conflict_rule="Project (.cursor/skills, .agents/skills) overrides Global (~/.cursor/skills).",
        update_uninstall_notes="Folder-based management in .cursor/skills/<name>.",
    ),
    "windsurf": PlatformSpec(
        platform_id="windsurf",
        display_name="Windsurf",
        doc_reference="docs.windsurf.com Cascade Skills",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=".windsurf/skills",
        global_skills_dir=".codeium/windsurf/skills",
        global_detect_dir=".codeium/windsurf",
        discovery_mechanism="Cascade indexes name and description for on-demand activation.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "Claude Code .claude-plugin hooks and allowed-tools are unsupported",
        ],
        conflict_rule="Project (.windsurf/skills) takes precedence over Global (~/.codeium/windsurf/skills).",
        update_uninstall_notes="Folder-based management inside .windsurf/skills/<name>.",
    ),
    "vscode_copilot": PlatformSpec(
        platform_id="vscode_copilot",
        display_name="VS Code / GitHub Copilot",
        doc_reference="code.visualstudio.com & docs.github.com Agent Skills",
        supported_formats=["SKILL.md", ".github/copilot-instructions.md (conversion)"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=".github/skills",
        global_skills_dir=".copilot/skills",
        global_detect_dir=".copilot",
        discovery_mechanism="Copilot Agent Mode & Agent Skills panel read .github/skills and .agents/skills.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "Claude-specific allowed-tools rule syntax may not map 1:1 to Copilot tool permissions",
        ],
        conflict_rule="Project (.github/skills, .agents/skills) overrides user-level (~/.copilot/skills).",
        update_uninstall_notes="Folder-based or Agent Skills panel management.",
    ),
    "gemini_cli": PlatformSpec(
        platform_id="gemini_cli",
        display_name="Gemini CLI",
        doc_reference="geminicli.com & google-gemini/gemini-cli Agent Skills docs",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=".gemini/skills",
        global_skills_dir=".gemini/skills",
        global_detect_dir=".gemini",
        discovery_mechanism="Progressive disclosure across workspace, user, extension, and built-in tiers.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "GEMINI.md is permanent context, not an on-demand Skill",
            "Claude-specific allowed-tools syntax not natively standardized",
        ],
        conflict_rule="Workspace (.gemini/skills, .agents/skills) > User (~/.gemini/skills) > Extension > Built-in.",
        update_uninstall_notes="Managed via filesystem or `gemini skills` / `/skills reload`.",
    ),
    "agentskills_generic": PlatformSpec(
        platform_id="agentskills_generic",
        display_name="Generic AgentSkills.io Frameworks",
        doc_reference="agentskills.io specification",
        supported_formats=["SKILL.md"],
        required_files=["SKILL.md"],
        dir_structure=["SKILL.md", "scripts/", "references/", "assets/"],
        project_skills_dir=".agents/skills",
        global_skills_dir=".agents/skills",
        global_detect_dir=".agents",
        discovery_mechanism="Standard agentskills.io YAML frontmatter + Markdown progressive disclosure.",
        supports_allowed_tools=False,
        supports_directory_install=True,
        unsupported_features=[
            "Experimental allowed-tools and vendor-specific metadata may be ignored",
        ],
        conflict_rule="Project (.agents/skills) overrides Global (~/.agents/skills).",
        update_uninstall_notes="Standard folder-based replacement.",
    ),
}

CONVERTIBLE_FILE_SUFFIXES = (".mdc", ".md")


def evaluate_rule_to_skill_conversion(target: Path) -> ConversionReviewReport:
    """Semantically evaluate converting a Rule, Instruction, or Workflow into a Skill."""
    resolved = target.resolve()
    name_lower = resolved.name.lower()

    if resolved.is_file():
        raw = resolved.read_text(encoding="utf-8", errors="replace")
        if resolved.suffix.lower() == ".mdc":
            scope_changes = [
                "Cursor .mdc Rule will be converted to an on-demand progressive Skill (SKILL.md)."
            ]
            if "alwaysapply: true" in raw.lower():
                scope_changes.append(
                    "CRITICAL SCOPE CHANGE: .mdc has 'alwaysApply: true' (always injected), whereas SKILL.md loads only on demand."
                )
            if "globs:" in raw.lower():
                scope_changes.append(
                    "SCOPE CHANGE: .mdc 'globs' file-pattern auto-triggering has no direct equivalent in standard SKILL.md frontmatter."
                )
            return ConversionReviewReport(
                source_path=str(resolved),
                source_classification="rule",
                needs_review=True,
                scope_changes=scope_changes,
                diff_summary=f"Convert Cursor rule '{resolved.name}' -> SKILL.md (activation semantics change).",
            )

        if name_lower in {"agents.md", "gemini.md", "claude.md", "copilot-instructions.md"}:
            return ConversionReviewReport(
                source_path=str(resolved),
                source_classification="instruction",
                needs_review=True,
                scope_changes=[
                    f"CRITICAL SCOPE CHANGE: '{resolved.name}' is an always-on/hierarchical directory instruction, "
                    "whereas SKILL.md uses on-demand progressive disclosure."
                ],
                diff_summary=f"Convert instruction '{resolved.name}' -> SKILL.md (always-on -> on-demand).",
            )

        if resolved.suffix.lower() in {".yml", ".yaml", ".json"}:
            return ConversionReviewReport(
                source_path=str(resolved),
                source_classification="workflow",
                needs_review=True,
                scope_changes=[
                    f"Workflow '{resolved.name}' steps will be wrapped as agent procedural instructions (no CI runner trigger)."
                ],
                diff_summary=f"Convert workflow '{resolved.name}' -> SKILL.md.",
            )

    if resolved.is_dir():
        for rel in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", ".github/copilot-instructions.md"):
            if (resolved / rel).is_file():
                return ConversionReviewReport(
                    source_path=str(resolved / rel),
                    source_classification="instruction",
                    needs_review=True,
                    scope_changes=[
                        f"CRITICAL SCOPE CHANGE: Directory relies on always-on instruction '{rel}', "
                        "which changes activation scope if converted to SKILL.md."
                    ],
                    diff_summary=f"Convert directory instruction '{rel}' -> SKILL.md.",
                )
        if (resolved / ".cursor" / "rules").is_dir():
            return ConversionReviewReport(
                source_path=str(resolved / ".cursor" / "rules"),
                source_classification="rule",
                needs_review=True,
                scope_changes=[
                    "Directory contains Cursor .mdc rules with rule-specific triggers (alwaysApply/globs)."
                ],
                diff_summary="Convert .cursor/rules -> SKILL.md.",
            )

    return ConversionReviewReport(
        source_path=str(resolved),
        source_classification="unknown",
        needs_review=True,
        scope_changes=["Input is not a native SKILL.md package; manual review recommended."],
    )


def _infer_convertible_input(target: Path) -> tuple[bool, str]:
    """Check if a file or directory is a convertible instruction/prompt/workflow rather than SKILL.md."""
    if target.is_file():
        name_lower = target.name.lower()
        if target.suffix.lower() == ".mdc" or name_lower in {
            "agents.md",
            "gemini.md",
            "claude.md",
            "copilot-instructions.md",
        }:
            return True, f"Convertible instruction file ({target.name})"
        if target.suffix.lower() in {".yml", ".yaml", ".json"}:
            return True, f"Convertible workflow file ({target.name})"
        return False, f"Unrecognized standalone file ({target.name})"

    if target.is_dir():
        for candidate in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", ".cursor/rules", ".github/copilot-instructions.md"):
            if (target / candidate).exists():
                return True, f"Directory contains convertible {candidate}"
    return False, "Missing SKILL.md and no recognized convertible format found"


class CompatibilityEngine:
    """Evaluates skill/resource compatibility against documented AI platform specifications."""

    def __init__(self, specs: dict[str, PlatformSpec] | None = None) -> None:
        self.specs = specs or PLATFORM_SPECS

    def list_platforms(self) -> list[PlatformSpec]:
        """Return all registered platform specifications."""
        return list(self.specs.values())

    def assess(
        self,
        target: Path,
        platform_id: str,
        resource_kind: ResourceKind | None = None,
    ) -> CompatibilityAssessment:
        """Assess compatibility of target skill/resource against a single platform."""
        spec = self.specs.get(platform_id)
        if spec is None:
            return CompatibilityAssessment(
                platform_id=platform_id,
                display_name=platform_id,
                level=CompatibilityLevel.UNKNOWN,
                resource_kind=resource_kind or ResourceKind.CONVERTIBLE_REPO,
                reasons=[f"Unknown platform '{platform_id}': no documented specification registered."],
                verified_against_docs=False,
            )

        resolved = target.resolve()

        if resource_kind in {
            ResourceKind.MCP_SERVER,
            ResourceKind.FRAMEWORK_LIBRARY,
            ResourceKind.TOOL_PLUGIN,
        }:
            return CompatibilityAssessment(
                platform_id=spec.platform_id,
                display_name=spec.display_name,
                level=CompatibilityLevel.UNSUPPORTED,
                resource_kind=resource_kind,
                reasons=[
                    f"Resource kind '{resource_kind.value}' is not a Skill package and cannot be installed as SKILL.md."
                ],
                target_format="N/A",
            )

        if resolved.is_file() or not (resolved / "SKILL.md").is_file():
            convertible, note = _infer_convertible_input(resolved)
            if convertible or resource_kind in {
                ResourceKind.AGENT_INSTRUCTION,
                ResourceKind.SYSTEM_PROMPT,
                ResourceKind.WORKFLOW_TEMPLATE,
            }:
                review = evaluate_rule_to_skill_conversion(resolved)
                return CompatibilityAssessment(
                    platform_id=spec.platform_id,
                    display_name=spec.display_name,
                    level=CompatibilityLevel.SUPPORTED_WITH_CONVERSION,
                    resource_kind=resource_kind or ResourceKind.AGENT_INSTRUCTION,
                    reasons=[f"{note}; requires conversion to SKILL.md via transform_skill/Creator."],
                    warnings=list(review.scope_changes),
                    conversion_required=True,
                    conversion_review=review,
                    target_format=".skill" if spec.platform_id == "claude_ai" else "SKILL.md",
                )
            return CompatibilityAssessment(
                platform_id=spec.platform_id,
                display_name=spec.display_name,
                level=CompatibilityLevel.UNSUPPORTED,
                resource_kind=resource_kind or ResourceKind.CONVERTIBLE_REPO,
                reasons=[note],
                target_format="N/A",
            )

        analysis = analyze_skill_directory(resolved)
        facts = analysis.verified_facts
        if not facts.frontmatter_valid:
            return CompatibilityAssessment(
                platform_id=spec.platform_id,
                display_name=spec.display_name,
                level=CompatibilityLevel.UNSUPPORTED,
                resource_kind=ResourceKind.NATIVE_SKILL,
                reasons=[f"Invalid SKILL.md frontmatter: {'; '.join(facts.frontmatter_errors)}"],
                target_format="SKILL.md",
            )

        warnings: list[str] = []
        partial_reasons: list[str] = []

        if facts.declared_allowed_tools and not spec.supports_allowed_tools:
            partial_reasons.append(
                f"Skill declares allowed-tools ({', '.join(facts.declared_allowed_tools)}), "
                f"which {spec.display_name} does not natively enforce."
            )

        if facts.skill_md_lines > 500:
            warnings.append(
                f"SKILL.md is {facts.skill_md_lines} lines (>500); progressive disclosure may degrade."
            )

        skill_md_bytes = (resolved / "SKILL.md").stat().st_size
        if spec.platform_id.startswith("antigravity") and skill_md_bytes > 24_000:
            warnings.append(
                f"SKILL.md is {skill_md_bytes} bytes (>24,000 byte Antigravity preloaded body limit)."
            )

        if "resources" in facts.directories_present and spec.platform_id in {"claude_code", "claude_ai", "cursor"}:
            warnings.append("Uses 'resources/' directory (Antigravity convention); standard spec prefers 'references/' or 'assets/'.")

        if spec.platform_id == "claude_ai":
            return CompatibilityAssessment(
                platform_id=spec.platform_id,
                display_name=spec.display_name,
                level=CompatibilityLevel.SUPPORTED_WITH_CONVERSION,
                resource_kind=ResourceKind.NATIVE_SKILL,
                reasons=["Claude.ai requires packaging folder into a distributable .skill zip archive."],
                warnings=warnings + partial_reasons,
                conversion_required=True,
                target_format=".skill",
            )

        if partial_reasons:
            return CompatibilityAssessment(
                platform_id=spec.platform_id,
                display_name=spec.display_name,
                level=CompatibilityLevel.PARTIALLY_SUPPORTED,
                resource_kind=ResourceKind.NATIVE_SKILL,
                reasons=partial_reasons,
                warnings=warnings,
                target_format="SKILL.md",
            )

        return CompatibilityAssessment(
            platform_id=spec.platform_id,
            display_name=spec.display_name,
            level=CompatibilityLevel.NATIVE_SUPPORTED,
            resource_kind=ResourceKind.NATIVE_SKILL,
            reasons=[f"Compliant SKILL.md supported natively by {spec.display_name} ({spec.doc_reference})."],
            warnings=warnings,
            target_format="SKILL.md",
        )

    def build_matrix(
        self,
        target: Path,
        platforms: list[str] | None = None,
        resource_kind: ResourceKind | None = None,
    ) -> CompatibilityMatrix:
        """Build a CompatibilityMatrix across specified or all documented platforms."""
        chosen = platforms or list(self.specs.keys())
        assessments = {
            pid: self.assess(target, pid, resource_kind=resource_kind)
            for pid in chosen
        }
        return CompatibilityMatrix(
            resource_name=target.name,
            source_path=str(target.resolve()),
            assessments=assessments,
        )
