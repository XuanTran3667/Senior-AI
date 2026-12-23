"""Source adapter for GitHub repositories and skill packages."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from uase.adapters import DiscoveryQuery
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def classify_github_repo(item: dict[str, Any]) -> ResourceKind:
    """Classify a GitHub repository into one of the 8 distinct ResourceKinds."""
    name = str(item.get("name") or "").lower()
    desc = str(item.get("description") or "").lower()
    topics = [str(t).lower() for t in (item.get("topics") or [])]
    joined = " ".join([name, desc, *topics])

    if any(tok in joined for tok in ("agent-skill", "agent-skills", "claude-skill", "claude-skills", "skill.md", "skills.sh")):
        return ResourceKind.NATIVE_SKILL
    if any(tok in joined for tok in ("mcp-server", "model-context-protocol", "mcp server")):
        return ResourceKind.MCP_SERVER
    if any(tok in joined for tok in ("agents.md", "cursorrules", "copilot-instructions", "system-prompt", "system prompt")):
        return ResourceKind.AGENT_INSTRUCTION if "prompt" not in joined else ResourceKind.SYSTEM_PROMPT
    if any(tok in joined for tok in ("workflow", "github-action", "n8n", "dify", "automation-template")):
        return ResourceKind.WORKFLOW_TEMPLATE
    if any(tok in joined for tok in ("plugin", "extension", "cli-tool")):
        return ResourceKind.TOOL_PLUGIN
    if any(tok in joined for tok in ("framework", "sdk", "agent-framework", "multi-agent")):
        return ResourceKind.FRAMEWORK_LIBRARY
    return ResourceKind.CONVERTIBLE_REPO


def infer_maintenance_status(item: dict[str, Any], now: datetime | None = None) -> MaintenanceStatus:
    """Determine repository maintenance status from archived flag and pushed_at timestamp."""
    if item.get("archived"):
        return MaintenanceStatus.ARCHIVED
    pushed = _parse_iso_dt(item.get("pushed_at") or item.get("updated_at"))
    if pushed is None:
        return MaintenanceStatus.UNKNOWN
    ref_now = now or datetime.now(timezone.utc)
    if ref_now - pushed > timedelta(days=365):
        return MaintenanceStatus.STALE
    return MaintenanceStatus.ACTIVE


class GitHubAdapter:
    """Adapter querying GitHub REST search API (optionally using GITHUB_TOKEN or gh auth)."""

    adapter_id = "github"
    display_name = "GitHub"

    def __init__(
        self,
        api_base: str = "https://api.github.com",
        client: httpx.Client | None = None,
        token: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self._client = client
        self.token = token or os.environ.get("GITHUB_TOKEN") or self._read_gh_token()
        self.timeout = timeout

    @staticmethod
    def _read_gh_token() -> str | None:
        """Read read-only token from gh CLI if already authenticated; fail silently otherwise."""
        try:
            proc = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            token = proc.stdout.strip()
            return token if proc.returncode == 0 and token else None
        except (OSError, subprocess.SubprocessError):
            return None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "uase-discovery/0.1",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search GitHub repositories matching query keywords and filters."""
        q_parts = [query.keywords.strip()]
        if query.domain:
            q_parts.append(query.domain.strip())
        if query.language:
            q_parts.append(f"language:{query.language.strip()}")
        if query.license:
            q_parts.append(f"license:{query.license.strip()}")
        if not query.include_archived:
            q_parts.append("archived:false")

        params = {
            "q": " ".join(p for p in q_parts if p),
            "sort": "stars",
            "order": "desc",
            "per_page": str(min(max(query.limit, 1), 50)),
        }
        url = f"{self.api_base}/search/repositories"
        if self._client is not None:
            resp = self._client.get(url, params=params, headers=self._headers(), timeout=self.timeout)
        else:
            resp = httpx.get(url, params=params, headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        items = resp.json().get("items", [])

        candidates: list[DiscoveryCandidate] = []
        for item in items:
            kind = classify_github_repo(item)
            if query.resource_kinds and kind not in query.resource_kinds:
                continue

            full_name = str(item.get("full_name") or "")
            license_obj = item.get("license") or {}
            spdx = license_obj.get("spdx_id") if isinstance(license_obj, dict) else None
            if spdx == "NOASSERTION":
                spdx = None
            status = infer_maintenance_status(item)

            unverified = ["version", "compatible_platforms"]
            if not spdx:
                unverified.append("license")
            if kind != ResourceKind.NATIVE_SKILL:
                unverified.append("skill_md_presence")

            candidates.append(
                DiscoveryCandidate(
                    id=f"github:{full_name}",
                    name=str(item.get("name") or full_name),
                    description=str(item.get("description") or ""),
                    functionality_summary=str(item.get("description") or ""),
                    resource_kind=kind,
                    source_adapter=self.adapter_id,
                    origin_url=str(item.get("html_url") or f"https://github.com/{full_name}"),
                    author_or_org=(item.get("owner") or {}).get("login"),
                    license=spdx,
                    language=item.get("language"),
                    topics=[str(t) for t in (item.get("topics") or [])],
                    popularity={
                        "stars": int(item.get("stargazers_count") or 0),
                        "forks": int(item.get("forks_count") or 0),
                    },
                    updated_at=item.get("pushed_at") or item.get("updated_at"),
                    maintenance_status=status,
                    unverified_fields=unverified,
                    raw_metadata={
                        "full_name": full_name,
                        "default_branch": item.get("default_branch"),
                        "archived": bool(item.get("archived")),
                    },
                )
            )
        return candidates[: query.limit]
