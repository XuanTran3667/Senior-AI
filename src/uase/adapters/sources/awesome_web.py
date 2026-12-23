"""Source adapter for curated Awesome-lists and web Skill/Tool directories."""

from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from uase.adapters import DiscoveryQuery
from uase.core.models import DiscoveryCandidate, MaintenanceStatus, ResourceKind

MARKDOWN_ENTRY_RE = re.compile(
    r"^\s*[-*]\s+\[([^\]]+)\]\((https?://[^)\s]+)\)(?:\s*[-–—:]\s*(.+))?$"
)


def _classify_awesome_entry(heading: str, name: str, desc: str, url: str) -> ResourceKind:
    text = f"{heading} {name} {desc} {url}".lower()
    if any(tok in text for tok in ("mcp", "model context protocol")):
        return ResourceKind.MCP_SERVER
    if any(tok in text for tok in ("system prompt", "prompts")):
        return ResourceKind.SYSTEM_PROMPT
    if any(tok in text for tok in ("agents.md", "cursorrules", "instruction", "rules")):
        return ResourceKind.AGENT_INSTRUCTION
    if any(tok in text for tok in ("workflow", "n8n", "dify", "github action")):
        return ResourceKind.WORKFLOW_TEMPLATE
    if any(tok in text for tok in ("framework", "sdk", "library")):
        return ResourceKind.FRAMEWORK_LIBRARY
    if any(tok in text for tok in ("skill", "skills.sh", "skill.md")):
        return ResourceKind.NATIVE_SKILL
    if any(tok in text for tok in ("plugin", "extension", "tool", "cli")):
        return ResourceKind.TOOL_PLUGIN
    return ResourceKind.CONVERTIBLE_REPO


def parse_awesome_markdown(markdown_text: str, source_url: str) -> list[DiscoveryCandidate]:
    """Extract structured DiscoveryCandidates from a Markdown curated list without executing anything."""
    current_heading = ""
    candidates: list[DiscoveryCandidate] = []

    for line in markdown_text.splitlines():
        heading_match = re.match(r"^#{1,4}\s+(.+)$", line.strip())
        if heading_match:
            current_heading = heading_match.group(1).strip()
            continue

        entry_match = MARKDOWN_ENTRY_RE.match(line)
        if not entry_match:
            continue

        name = entry_match.group(1).strip()
        url = entry_match.group(2).strip()
        desc = (entry_match.group(3) or "").strip()
        kind = _classify_awesome_entry(current_heading, name, desc, url)
        parsed = urlparse(url)
        slug = f"{parsed.netloc}{parsed.path}".strip("/")
        author = parsed.path.strip("/").split("/")[0] if parsed.path.strip("/") else parsed.netloc

        candidates.append(
            DiscoveryCandidate(
                id=f"awesome_web:{slug}",
                name=name,
                description=desc or f"Curated entry under '{current_heading}'",
                functionality_summary=desc or f"Listed in curated directory ({source_url}).",
                resource_kind=kind,
                source_adapter="awesome_web",
                origin_url=url,
                author_or_org=author,
                topics=[current_heading] if current_heading else [],
                maintenance_status=MaintenanceStatus.UNKNOWN,
                unverified_fields=["license", "version", "updated_at", "maintenance_status"],
                raw_metadata={"curated_list": source_url, "section": current_heading},
            )
        )
    return candidates


class AwesomeWebAdapter:
    """Adapter fetching and classifying curated Markdown awesome-lists and web indexes."""

    adapter_id = "awesome_web"
    display_name = "Curated Awesome Lists & Web"

    DEFAULT_LIST_URLS = [
        "https://raw.githubusercontent.com/ComposioHQ/awesome-claude-skills/main/README.md",
    ]

    def __init__(
        self,
        list_urls: list[str] | None = None,
        local_files: list[Path] | None = None,
        client: httpx.Client | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.list_urls = list_urls if list_urls is not None else list(self.DEFAULT_LIST_URLS)
        self.local_files = local_files or []
        self._client = client
        self.timeout = timeout

    def _fetch_text(self, url: str) -> str:
        for attempt in range(2):
            if self._client is not None:
                resp = self._client.get(url, timeout=self.timeout, follow_redirects=True)
            else:
                resp = httpx.get(url, timeout=self.timeout, follow_redirects=True)
            if resp.status_code == 429 and attempt == 0:
                retry_after = min(float(resp.headers.get("Retry-After", "1")), 3.0)
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            return resp.text
        return ""

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search configured local/remote curated lists matching keywords and resource kinds."""
        kw_tokens = [t.lower() for t in query.keywords.split() if t.strip()]
        all_candidates: list[DiscoveryCandidate] = []

        for local_path in self.local_files:
            if local_path.is_file():
                text = local_path.read_text(encoding="utf-8", errors="replace")
                all_candidates.extend(parse_awesome_markdown(text, local_path.as_uri()))

        for url in self.list_urls:
            text = self._fetch_text(url)
            all_candidates.extend(parse_awesome_markdown(text, url))

        filtered: list[DiscoveryCandidate] = []
        for item in all_candidates:
            if query.resource_kinds and item.resource_kind not in query.resource_kinds:
                continue
            haystack = f"{item.name} {item.description} {' '.join(item.topics)} {item.origin_url}".lower()
            if kw_tokens and not all(tok in haystack for tok in kw_tokens):
                continue
            filtered.append(item)
        return filtered[: query.limit]
