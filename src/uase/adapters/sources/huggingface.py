"""Source adapter for Hugging Face Hub (Spaces, Datasets, and Models)."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from uase.adapters import DiscoveryQuery
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


def _hf_maintenance(last_modified: str | None) -> MaintenanceStatus:
    if not last_modified:
        return MaintenanceStatus.UNKNOWN
    try:
        dt = datetime.fromisoformat(last_modified.replace("Z", "+00:00"))
    except ValueError:
        return MaintenanceStatus.UNKNOWN
    if datetime.now(timezone.utc) - dt > timedelta(days=365):
        return MaintenanceStatus.STALE
    return MaintenanceStatus.ACTIVE


def _classify_hf_item(hub_type: str, item: dict[str, Any]) -> ResourceKind:
    """Classify HF resource without blindly labeling everything as native_skill."""
    item_id = str(item.get("id") or "").lower()
    tags = [str(t).lower() for t in (item.get("tags") or [])]
    joined = " ".join([item_id, *tags])

    if any(k in joined for k in ("agent-skill", "agent-skills", "skill.md", "skills.sh")):
        return ResourceKind.NATIVE_SKILL
    if any(k in joined for k in ("mcp", "model-context-protocol")):
        return ResourceKind.MCP_SERVER
    if hub_type == "datasets" and any(k in joined for k in ("prompt", "system-prompt", "instruction")):
        return ResourceKind.SYSTEM_PROMPT
    if hub_type == "spaces":
        return ResourceKind.TOOL_PLUGIN
    if hub_type == "models":
        return ResourceKind.FRAMEWORK_LIBRARY
    return ResourceKind.CONVERTIBLE_REPO


class HuggingFaceAdapter:
    """Adapter querying Hugging Face Hub REST APIs with rate-limit awareness."""

    adapter_id = "huggingface"
    display_name = "Hugging Face Hub"

    def __init__(
        self,
        base_url: str = "https://huggingface.co",
        client: httpx.Client | None = None,
        token: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client
        self.token = token or os.environ.get("HF_TOKEN")
        self.timeout = timeout

    def _get_json(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        url = f"{self.base_url}{path}"
        headers = {"User-Agent": "uase-discovery/0.1"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        for attempt in range(2):
            if self._client is not None:
                resp = self._client.get(url, params=params, headers=headers, timeout=self.timeout)
            else:
                resp = httpx.get(url, params=params, headers=headers, timeout=self.timeout)

            if resp.status_code == 429 and attempt == 0:
                retry_after = min(float(resp.headers.get("Retry-After", "1")), 3.0)
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []
        return []

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search Hugging Face Spaces, Datasets, and Models."""
        per_type = max(1, min(query.limit, 10))
        candidates: list[DiscoveryCandidate] = []

        endpoints = (
            ("spaces", "/api/spaces", "spaces"),
            ("datasets", "/api/datasets", "datasets"),
            ("models", "/api/models", "models"),
        )
        for hub_type, api_path, url_prefix in endpoints:
            items = self._get_json(
                api_path,
                params={"search": query.keywords.strip(), "limit": str(per_type), "full": "false"},
            )
            for item in items:
                repo_id = str(item.get("id") or "")
                if not repo_id:
                    continue
                kind = _classify_hf_item(hub_type, item)
                if query.resource_kinds and kind not in query.resource_kinds:
                    continue

                tags = [str(t) for t in (item.get("tags") or [])]
                license_tag = next((t.split(":", 1)[1] for t in tags if t.startswith("license:")), None)
                author = item.get("author") or (repo_id.split("/")[0] if "/" in repo_id else None)
                web_path = f"{url_prefix}/{repo_id}" if hub_type != "models" else repo_id
                origin_url = f"{self.base_url}/{web_path}"
                last_mod = item.get("lastModified")

                unverified = ["version", "compatible_platforms"]
                if not license_tag:
                    unverified.append("license")
                if kind != ResourceKind.NATIVE_SKILL:
                    unverified.append("skill_md_presence")

                candidates.append(
                    DiscoveryCandidate(
                        id=f"hf:{hub_type}:{repo_id}",
                        name=repo_id.split("/")[-1],
                        description=f"Hugging Face {hub_type[:-1]} '{repo_id}'",
                        functionality_summary=f"Hugging Face {hub_type[:-1]} with tags: {', '.join(tags[:6]) or 'none'}.",
                        resource_kind=kind,
                        source_adapter=self.adapter_id,
                        origin_url=origin_url,
                        author_or_org=str(author) if author else None,
                        license=license_tag,
                        topics=tags[:12],
                        popularity={
                            "likes": int(item.get("likes") or 0),
                            "downloads": int(item.get("downloads") or 0),
                        },
                        updated_at=last_mod,
                        maintenance_status=_hf_maintenance(last_mod),
                        unverified_fields=unverified,
                        raw_metadata={"hub_type": hub_type, "id": repo_id},
                    )
                )

        candidates.sort(
            key=lambda c: c.popularity.get("likes", 0) * 5 + c.popularity.get("downloads", 0),
            reverse=True,
        )
        return candidates[: query.limit]
