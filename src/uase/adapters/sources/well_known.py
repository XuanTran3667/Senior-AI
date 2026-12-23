"""Source adapter for RFC 8615 /.well-known/agent-skills/index.json endpoints."""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from uase.adapters import DiscoveryQuery
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


class WellKnownAdapter:
    """Adapter discovering skills published via /.well-known/agent-skills/index.json."""

    adapter_id = "well_known"
    display_name = "Well-Known Agent Skills"

    WELL_KNOWN_PATHS = (
        "/.well-known/agent-skills/index.json",
        "/.well-known/skills/index.json",
    )

    def __init__(
        self,
        endpoints: list[str] | None = None,
        client: httpx.Client | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.endpoints = endpoints or []
        self._client = client
        self.timeout = timeout

    def fetch_index(self, base_url: str) -> list[dict]:
        """Fetch and validate a well-known skills index from a base HTTPS URL."""
        parsed = urlparse(base_url.strip())
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            return []
        origin = f"{parsed.scheme}://{parsed.netloc}"

        for suffix in self.WELL_KNOWN_PATHS:
            url = f"{origin}{suffix}"
            try:
                if self._client is not None:
                    resp = self._client.get(url, timeout=self.timeout)
                else:
                    resp = httpx.get(url, timeout=self.timeout)
                if resp.status_code != 200:
                    continue
                data = resp.json()
                skills = data.get("skills")
                if isinstance(skills, list):
                    return skills
            except (httpx.HTTPError, ValueError):
                continue
        return []

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search configured well-known endpoints matching query keywords."""
        if query.resource_kinds and ResourceKind.NATIVE_SKILL not in query.resource_kinds:
            return []

        kw_tokens = [t.lower() for t in query.keywords.split() if t.strip()]
        results: list[DiscoveryCandidate] = []

        for endpoint in self.endpoints:
            host = urlparse(endpoint).netloc
            for entry in self.fetch_index(endpoint):
                name = str(entry.get("name") or "")
                desc = str(entry.get("description") or "")
                haystack = f"{name} {desc}".lower()
                if kw_tokens and not any(tok in haystack for tok in kw_tokens):
                    continue
                skill_url = str(entry.get("url") or f"{endpoint.rstrip('/')}/{name}")
                results.append(
                    DiscoveryCandidate(
                        id=f"well_known:{host}/{name}",
                        name=name,
                        description=desc,
                        functionality_summary=desc,
                        resource_kind=ResourceKind.NATIVE_SKILL,
                        source_adapter=self.adapter_id,
                        origin_url=skill_url,
                        author_or_org=host,
                        compatible_platforms=["agentskills.io"],
                        maintenance_status=MaintenanceStatus.ACTIVE,
                        unverified_fields=["license", "version", "updated_at"],
                        raw_metadata={"endpoint": endpoint, "entry": entry},
                    )
                )
        return results[: query.limit]
