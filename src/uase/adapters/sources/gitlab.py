"""Source adapter for GitLab.com and self-hosted GitLab instances (REST API v4)."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from uase.adapters import DiscoveryQuery
from uase.adapters.sources.github import classify_github_repo
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


def _gitlab_maintenance(item: dict[str, Any]) -> MaintenanceStatus:
    if item.get("archived"):
        return MaintenanceStatus.ARCHIVED
    last_act = item.get("last_activity_at")
    if not last_act:
        return MaintenanceStatus.UNKNOWN
    try:
        dt = datetime.fromisoformat(str(last_act).replace("Z", "+00:00"))
    except ValueError:
        return MaintenanceStatus.UNKNOWN
    if datetime.now(timezone.utc) - dt > timedelta(days=365):
        return MaintenanceStatus.STALE
    return MaintenanceStatus.ACTIVE


class GitLabAdapter:
    """Adapter querying GitLab REST API v4 projects endpoint."""

    adapter_id = "gitlab"
    display_name = "GitLab"

    def __init__(
        self,
        base_url: str = "https://gitlab.com",
        client: httpx.Client | None = None,
        token: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client
        self.token = token or os.environ.get("GITLAB_TOKEN")
        self.timeout = timeout

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search GitLab projects matching keywords and filters."""
        params: dict[str, str] = {
            "search": query.keywords.strip(),
            "order_by": "star_count",
            "sort": "desc",
            "per_page": str(min(max(query.limit, 1), 30)),
            "simple": "false",
        }
        if not query.include_archived:
            params["archived"] = "false"

        headers = {"User-Agent": "uase-discovery/0.1"}
        if self.token:
            headers["PRIVATE-TOKEN"] = self.token

        url = f"{self.base_url}/api/v4/projects"
        items: list[dict[str, Any]] = []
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
            payload = resp.json()
            items = payload if isinstance(payload, list) else []
            break

        candidates: list[DiscoveryCandidate] = []
        for item in items:
            topics = item.get("topics") or item.get("tag_list") or []
            pseudo_repo = {
                "name": item.get("name"),
                "description": item.get("description"),
                "topics": topics,
            }
            kind = classify_github_repo(pseudo_repo)
            if query.resource_kinds and kind not in query.resource_kinds:
                continue

            full_path = str(item.get("path_with_namespace") or item.get("name") or "")
            lic_obj = item.get("license")
            spdx = lic_obj.get("key") if isinstance(lic_obj, dict) else None
            if isinstance(spdx, str):
                spdx = spdx.upper() if spdx.lower() in {"mit", "gpl-3.0", "apache-2.0"} else spdx
            status = _gitlab_maintenance(item)

            unverified = ["version", "compatible_platforms"]
            if not spdx:
                unverified.append("license")
            if kind != ResourceKind.NATIVE_SKILL:
                unverified.append("skill_md_presence")

            ns = item.get("namespace") or {}
            candidates.append(
                DiscoveryCandidate(
                    id=f"gitlab:{full_path}",
                    name=str(item.get("name") or full_path),
                    description=str(item.get("description") or ""),
                    functionality_summary=str(item.get("description") or ""),
                    resource_kind=kind,
                    source_adapter=self.adapter_id,
                    origin_url=str(item.get("web_url") or f"{self.base_url}/{full_path}"),
                    author_or_org=ns.get("path") if isinstance(ns, dict) else None,
                    license=spdx,
                    topics=[str(t) for t in topics],
                    popularity={
                        "stars": int(item.get("star_count") or 0),
                        "forks": int(item.get("forks_count") or 0),
                    },
                    updated_at=item.get("last_activity_at"),
                    maintenance_status=status,
                    unverified_fields=unverified,
                    raw_metadata={"id": item.get("id"), "path_with_namespace": full_path},
                )
            )
        return candidates[: query.limit]
