"""Source adapter for scanning local workspace and global skill/instruction roots."""

from __future__ import annotations

from pathlib import Path

from uase.adapters import DiscoveryQuery
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


class LocalFsAdapter:
    """Adapter scanning local directories for skills, instructions, MCP configs, and workflows."""

    adapter_id = "local_fs"
    display_name = "Local Filesystem"

    def __init__(self, roots: list[Path] | None = None) -> None:
        self.roots = roots or [Path.cwd()]

    def _scan_root(self, root: Path) -> list[DiscoveryCandidate]:
        if not root.exists():
            return []
        candidates: list[DiscoveryCandidate] = []
        seen_paths: set[Path] = set()

        for skill_md in root.rglob("SKILL.md"):
            if any(part in {".git", "node_modules", ".venv"} for part in skill_md.parts):
                continue
            skill_dir = skill_md.parent.resolve()
            if skill_dir in seen_paths:
                continue
            seen_paths.add(skill_dir)
            raw = skill_md.read_text(encoding="utf-8", errors="replace")
            fm = parse_and_validate_frontmatter(raw)
            name = str(fm.data.get("name") or skill_dir.name)
            desc = str(fm.data.get("description") or "")
            candidates.append(
                DiscoveryCandidate(
                    id=f"local:{skill_dir.as_posix()}",
                    name=name,
                    description=desc,
                    functionality_summary=desc,
                    resource_kind=ResourceKind.NATIVE_SKILL,
                    source_adapter=self.adapter_id,
                    origin_url=skill_dir.as_uri(),
                    license=fm.data.get("license") if isinstance(fm.data.get("license"), str) else None,
                    compatible_platforms=["agentskills.io"],
                    maintenance_status=MaintenanceStatus.ACTIVE,
                    unverified_fields=[] if fm.valid else ["frontmatter_validity"],
                    raw_metadata={"local_path": str(skill_dir)},
                )
            )

        for instr_name in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", "copilot-instructions.md"):
            for instr in root.rglob(instr_name):
                if any(part in {".git", "node_modules", ".venv"} for part in instr.parts):
                    continue
                resolved = instr.resolve()
                candidates.append(
                    DiscoveryCandidate(
                        id=f"local:{resolved.as_posix()}",
                        name=f"{instr.parent.name}/{instr.name}",
                        description=f"Agent instruction file ({instr.name})",
                        functionality_summary="Project/directory agent rules and instructions.",
                        resource_kind=ResourceKind.AGENT_INSTRUCTION,
                        source_adapter=self.adapter_id,
                        origin_url=resolved.as_uri(),
                        maintenance_status=MaintenanceStatus.ACTIVE,
                        raw_metadata={"local_path": str(resolved)},
                    )
                )

        return candidates

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search local roots and filter by keywords and resource kind."""
        kw_tokens = [t.lower() for t in query.keywords.split() if t.strip()]
        all_items: list[DiscoveryCandidate] = []
        for root in self.roots:
            all_items.extend(self._scan_root(root))

        filtered: list[DiscoveryCandidate] = []
        for item in all_items:
            if query.resource_kinds and item.resource_kind not in query.resource_kinds:
                continue
            haystack = f"{item.name} {item.description} {item.origin_url}".lower()
            if kw_tokens and not all(tok in haystack for tok in kw_tokens):
                continue
            filtered.append(item)
        return filtered[: query.limit]
