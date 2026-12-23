"""Canonical Pydantic models for UASE across discovery, analysis, security, and registry."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ResourceKind(str, Enum):
    """Distinct resource types discovered across the AI ecosystem (never merged)."""

    NATIVE_SKILL = "native_skill"
    AGENT_INSTRUCTION = "agent_instruction"
    SYSTEM_PROMPT = "system_prompt"
    MCP_SERVER = "mcp_server"
    TOOL_PLUGIN = "tool_plugin"
    WORKFLOW_TEMPLATE = "workflow_template"
    FRAMEWORK_LIBRARY = "framework_library"
    CONVERTIBLE_REPO = "convertible_repo"


class MaintenanceStatus(str, Enum):
    """Repository / source maintenance state."""

    ACTIVE = "active"
    STALE = "stale"
    ARCHIVED = "archived"
    UNKNOWN = "unknown"


class SecuritySeverity(str, Enum):
    """Severity levels for security and trust findings."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DiscoveryCandidate(BaseModel):
    """Normalized search result produced by any SourceAdapter."""

    id: str
    name: str
    description: str = ""
    functionality_summary: str = ""
    resource_kind: ResourceKind
    source_adapter: str
    origin_url: str
    author_or_org: str | None = None
    license: str | None = None
    version: str | None = None
    compatible_platforms: list[str] = Field(default_factory=list)
    language: str | None = None
    topics: list[str] = Field(default_factory=list)
    popularity: dict[str, Any] = Field(default_factory=dict)
    updated_at: str | None = None
    maintenance_status: MaintenanceStatus = MaintenanceStatus.UNKNOWN
    composable_with: list[str] = Field(default_factory=list)
    unverified_fields: list[str] = Field(default_factory=list)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class SecurityFinding(BaseModel):
    """Single static security, privacy, or path-safety finding."""

    rule_id: str
    category: str
    severity: SecuritySeverity
    file_path: str
    line_number: int | None = None
    snippet: str = ""
    description: str


class SecurityReport(BaseModel):
    """Aggregated Zero-Trust security scan result for a skill or repository."""

    passed: bool
    risk_level: str
    scan_scope: str = "static_analysis_only"
    untested_layers: list[str] = Field(
        default_factory=lambda: [
            "runtime_script_execution",
            "live_network_behavior",
            "llm_behavioral_eval",
            "supply_chain_dependencies",
        ]
    )
    findings: list[SecurityFinding] = Field(default_factory=list)
    scanned_files: int = 0
    auto_execution_blocked: bool = True


class VerifiedSkillFacts(BaseModel):
    """Strictly objective facts verified directly from files and schemas."""

    has_skill_md: bool
    frontmatter_valid: bool
    frontmatter_errors: list[str] = Field(default_factory=list)
    frontmatter_data: dict[str, Any] = Field(default_factory=dict)
    skill_md_lines: int = 0
    directories_present: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    internal_links: list[str] = Field(default_factory=list)
    broken_internal_links: list[str] = Field(default_factory=list)
    declared_license: str | None = None
    license_status: str = "missing"
    parent_repo_license: str | None = None
    parent_repo_license_source: str | None = None
    license_scope: str = "none"
    declared_allowed_tools: list[str] = Field(default_factory=list)
    external_dependencies: list[str] = Field(default_factory=list)
    required_permissions: list[str] = Field(default_factory=list)
    tree_hash_v2: str | None = None


class SubjectiveAssessment(BaseModel):
    """Heuristic quality assessments explicitly separated from verified facts."""

    instruction_clarity_score: float = Field(ge=0.0, le=10.0)
    reusability_score: float = Field(ge=0.0, le=10.0)
    technical_quality_score: float = Field(ge=0.0, le=10.0)
    progressive_disclosure_ok: bool
    compatibility_notes: dict[str, str] = Field(default_factory=dict)
    improvement_suggestions: list[str] = Field(default_factory=list)
    rationale: list[str] = Field(default_factory=list)


class AnalysisReport(BaseModel):
    """Complete Skill analysis report distinguishing facts, assessments, and unknowns."""

    skill_name: str
    source_path_or_url: str
    resource_kind: ResourceKind
    verified_facts: VerifiedSkillFacts
    assessments: SubjectiveAssessment
    unverified_claims: list[str] = Field(default_factory=list)
    security: SecurityReport


class RegistryEntry(BaseModel):
    """Managed skill record stored in the local UASE Registry."""

    id: str
    name: str
    description: str = ""
    version: str = "0.1.0"
    source: str = "local"
    source_url: str | None = None
    resource_kind: ResourceKind = ResourceKind.NATIVE_SKILL
    license: str | None = None
    added_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    test_status: str = "untested"
    security_status: str = "unscanned"
    compatible_platforms: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    category: str = "general"
    edit_history: list[dict[str, Any]] = Field(default_factory=list)
    relations: list[dict[str, str]] = Field(default_factory=list)
    tree_hash: str | None = None
    storage_path: str | None = None
    archived: bool = False
