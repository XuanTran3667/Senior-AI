"""Source adapter for the Model Context Protocol (MCP) Registry."""

from __future__ import annotations

import time
from typing import Any

import httpx

from uase.adapters import DiscoveryQuery
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


class McpRegistryAdapter:
    """Adapter querying the official MCP Registry API (strictly classifies results as mcp_server)."""

    adapter_id = "mcp_registry"
    display_name = "MCP Registry"

    def __init__(
        self,
        base_url: str = "https://registry.modelcontextprotocol.io",
        client: httpx.Client | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client
        self.timeout = timeout

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search MCP Registry servers; returns empty if caller explicitly excludes MCP_SERVER."""
        if query.resource_kinds and ResourceKind.MCP_SERVER not in query.resource_kinds:
            return []

        url = f"{self.base_url}/v0/servers"
        params = {
            "search": query.keywords.strip(),
            "limit": str(min(max(query.limit, 1), 30)),
        }
        headers = {"User-Agent": "uase-discovery/0.1"}

        payload: dict[str, Any] = {}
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
            raw = resp.json()
            payload = raw if isinstance(raw, dict) else {}
            break

        raw_servers = payload.get("servers") or []
        candidates: list[DiscoveryCandidate] = []
        for entry in raw_servers:
            # MCP Registry v0 wraps server details under `server` or returns flat objects
            srv = entry.get("server") if isinstance(entry, dict) and isinstance(entry.get("server"), dict) else entry
            if not isinstance(srv, dict):
                continue

            name = str(srv.get("name") or "")
            if not name:
                continue
            desc = str(srv.get("description") or "")
            repo_info = srv.get("repository") or {}
            origin_url = (
                repo_info.get("url")
                if isinstance(repo_info, dict) and repo_info.get("url")
                else f"{self.base_url}/v0/servers/{name}"
            )
            meta = entry.get("_meta") if isinstance(entry, dict) else {}
            official_meta = meta.get("io.modelcontextprotocol.registry/official") if isinstance(meta, dict) else {}
            updated_at = (
                official_meta.get("updatedAt")
                if isinstance(official_meta, dict)
                else srv.get("updated_at")
            )
            status_raw = str((official_meta or {}).get("status") or srv.get("status") or "active").lower()
            maint = MaintenanceStatus.ARCHIVED if status_raw == "deleted" else MaintenanceStatus.ACTIVE
            author = name.split("/")[0] if "/" in name else None

            candidates.append(
                DiscoveryCandidate(
                    id=f"mcp_registry:{name}",
                    name=name,
                    description=desc,
                    functionality_summary=desc or "MCP server registered in official MCP Registry.",
                    resource_kind=ResourceKind.MCP_SERVER,
                    source_adapter=self.adapter_id,
                    origin_url=str(origin_url),
                    author_or_org=author,
                    version=str(srv.get("version")) if srv.get("version") else None,
                    compatible_platforms=["mcp"],
                    updated_at=str(updated_at) if updated_at else None,
                    maintenance_status=maint,
                    unverified_fields=["license"],
                    raw_metadata={"server": srv},
                )
            )
        return candidates[: query.limit]
