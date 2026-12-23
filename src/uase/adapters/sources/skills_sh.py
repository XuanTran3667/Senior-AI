"""Source adapter for skills.sh leaderboard and search API."""

from __future__ import annotations

import httpx

from uase.adapters import DiscoveryQuery
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind


class SkillsShAdapter:
    """Adapter querying the public skills.sh search endpoint."""

    adapter_id = "skills_sh"
    display_name = "skills.sh"

    def __init__(
        self,
        base_url: str = "https://skills.sh",
        client: httpx.Client | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client
        self.timeout = timeout

    def _fetch(self, q: str, owner: str | None = None) -> list[dict]:
        params: dict[str, str] = {"q": q}
        if owner:
            params["owner"] = owner
        url = f"{self.base_url}/api/search"
        if self._client is not None:
            resp = self._client.get(url, params=params, timeout=self.timeout)
        else:
            resp = httpx.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        payload = resp.json()
        skills = payload.get("skills", [])
        return skills if isinstance(skills, list) else []

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search skills.sh, applying term-drop fallback when exact matches are sparse."""
        if query.resource_kinds and ResourceKind.NATIVE_SKILL not in query.resource_kinds:
            return []

        raw_items = self._fetch(query.keywords)
        seen_ids: set[str] = {str(item.get("id", "")) for item in raw_items if item.get("id")}

        terms = [t for t in query.keywords.strip().split() if t]
        if len(raw_items) < 10 and 2 <= len(terms) <= 6:
            for idx in range(len(terms)):
                subq = " ".join(t for j, t in enumerate(terms) if j != idx)
                try:
                    for item in self._fetch(subq):
                        item_id = str(item.get("id", ""))
                        if item_id and item_id not in seen_ids:
                            seen_ids.add(item_id)
                            raw_items.append(item)
                except httpx.HTTPError:
                    continue

        results: list[DiscoveryCandidate] = []
        for item in raw_items[: query.limit]:
            slug = str(item.get("id") or item.get("name") or "")
            name = str(item.get("name") or slug)
            source = str(item.get("source") or "")
            installs = int(item.get("installs") or 0)
            author = source.split("/")[0] if "/" in source else None
            results.append(
                DiscoveryCandidate(
                    id=f"skills_sh:{slug}",
                    name=name,
                    description=f"Skill listed on skills.sh (source: {source})" if source else "Skill listed on skills.sh",
                    functionality_summary="Community skill indexed by skills.sh (inspect SKILL.md to verify capabilities).",
                    resource_kind=ResourceKind.NATIVE_SKILL,
                    source_adapter=self.adapter_id,
                    origin_url=f"{self.base_url}/{slug}" if slug else self.base_url,
                    author_or_org=author,
                    compatible_platforms=["agentskills.io"],
                    popularity={"installs": installs},
                    maintenance_status=MaintenanceStatus.UNKNOWN,
                    unverified_fields=[
                        "license",
                        "version",
                        "updated_at",
                        "maintenance_status",
                        "functionality_summary",
                    ],
                    raw_metadata={"slug": slug, "source": source, "installs": installs},
                )
            )
        return results
