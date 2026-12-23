"""Pluggable adapter protocols for Discovery sources, AI platforms, and Eval runners."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from uase.core.models import DiscoveryCandidate, ResourceKind


@dataclass
class DiscoveryQuery:
    """Structured multi-source search query."""

    keywords: str
    domain: str | None = None
    platform: str | None = None
    platforms: list[str] = field(default_factory=list)
    include_unknown_platform: bool = False
    language: str | None = None
    license: str | None = None
    resource_kinds: list[ResourceKind] = field(default_factory=list)
    limit: int = 15
    include_archived: bool = False


@runtime_checkable
class SourceAdapter(Protocol):
    """Protocol implemented by every independent discovery source adapter."""

    adapter_id: str
    display_name: str

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        """Search this source and return normalized DiscoveryCandidate items."""
        ...
