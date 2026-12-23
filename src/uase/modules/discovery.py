"""Module 1 — Multi-source Skills Discovery, deduplication, and composition hints."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from uase.adapters import DiscoveryQuery, SourceAdapter
from uase.core.models import DiscoveryCandidate, ResourceKind

STOP_TOKENS = frozenset({
    "skill", "skills", "server", "agent", "agents", "listed", "source",
    "with", "from", "this", "that", "inspect", "community", "indexed",
})

ADOPTION_METRICS = ("installs", "downloads")
ENDORSEMENT_METRICS = ("stars", "likes")
NEUTRAL_POPULARITY_SCORE = 0.5
ADOPTION_WEIGHT = 0.55
ENDORSEMENT_WEIGHT = 0.45


@dataclass
class DiscoveryResult:
    """Aggregated multi-adapter search output with per-source error diagnostics."""

    query: DiscoveryQuery
    candidates: list[DiscoveryCandidate] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    popularity_scores: dict[str, float] = field(default_factory=dict)
    platform_statuses: dict[str, str] = field(default_factory=dict)
    filtered_unknown_platform_count: int = 0


def _safe_nonneg_float(value: Any) -> float | None:
    """Return a finite non-negative float, or None for missing/bool/negative/malformed inputs."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        try:
            num = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(num) or num < 0.0:
        return None
    return num


def _extract_signal_pair(candidate: DiscoveryCandidate) -> tuple[float | None, float | None]:
    """Extract normalized raw (adoption, endorsement) maxima without mixing incompatible scales."""
    pop = candidate.popularity if isinstance(candidate.popularity, dict) else {}
    adoption_vals = [v for k in ADOPTION_METRICS if (v := _safe_nonneg_float(pop.get(k))) is not None]
    endorse_vals = [v for k in ENDORSEMENT_METRICS if (v := _safe_nonneg_float(pop.get(k))) is not None]
    adoption = max(adoption_vals) if adoption_vals else None
    endorsement = max(endorse_vals) if endorse_vals else None
    return adoption, endorsement


def _log_normalize(value: float, max_value: float | None) -> float:
    if value <= 0.0:
        return 0.0
    if max_value is None:
        log_val = math.log1p(value)
        return log_val / (log_val + 1.0)
    denom = max(math.log1p(max_value), math.log1p(1.0))
    return min(1.0, math.log1p(value) / denom)


def _popularity_score(
    candidate: DiscoveryCandidate,
    *,
    max_adoption: float | None = None,
    max_endorsement: float | None = None,
) -> float:
    """Compute bounded [0.0, 1.0] normalized popularity; missing metrics stay neutral (0.5)."""
    adoption, endorsement = _extract_signal_pair(candidate)
    if adoption is None and endorsement is None:
        return NEUTRAL_POPULARITY_SCORE
    if adoption is not None and endorsement is not None:
        return round(
            ADOPTION_WEIGHT * _log_normalize(adoption, max_adoption)
            + ENDORSEMENT_WEIGHT * _log_normalize(endorsement, max_endorsement),
            6,
        )
    if adoption is not None:
        return round(_log_normalize(adoption, max_adoption), 6)
    assert endorsement is not None
    return round(_log_normalize(endorsement, max_endorsement), 6)


def _requested_platforms(query: DiscoveryQuery) -> list[str]:
    raw_items: list[str] = []
    if query.platform:
        raw_items.extend(part.strip().lower() for part in query.platform.split(",") if part.strip())
    for plat in query.platforms:
        if plat and plat.strip():
            raw_items.append(plat.strip().lower())
    seen: list[str] = []
    for item in raw_items:
        if item not in seen:
            seen.append(item)
    return seen


def _domain_tokens(candidate: DiscoveryCandidate) -> set[str]:
    text = f"{candidate.name} {candidate.description} {' '.join(candidate.topics)}".lower()
    return {t for t in re.findall(r"[a-z0-9]{3,}", text) if t not in STOP_TOKENS}


def annotate_composable_skills(candidates: list[DiscoveryCandidate]) -> None:
    """Detect complementary candidates (e.g. native_skill + mcp_server sharing domain tokens)."""
    mcp_servers = [c for c in candidates if c.resource_kind == ResourceKind.MCP_SERVER]
    native_skills = [c for c in candidates if c.resource_kind == ResourceKind.NATIVE_SKILL]

    for skill in native_skills:
        skill_tokens = _domain_tokens(skill)
        for mcp in mcp_servers:
            mcp_tokens = _domain_tokens(mcp)
            if skill_tokens & mcp_tokens:
                if mcp.id not in skill.composable_with:
                    skill.composable_with.append(mcp.id)
                if skill.id not in mcp.composable_with:
                    mcp.composable_with.append(skill.id)


class DiscoveryService:
    """Federates discovery across registered SourceAdapters without hard-coding a single vendor."""

    def __init__(self, adapters: list[SourceAdapter] | None = None) -> None:
        self._adapters: dict[str, SourceAdapter] = {}
        for adapter in adapters or []:
            self.register_adapter(adapter)

    def register_adapter(self, adapter: SourceAdapter) -> None:
        """Register or replace a source adapter by its adapter_id."""
        self._adapters[adapter.adapter_id] = adapter

    @property
    def adapter_ids(self) -> list[str]:
        """Return registered adapter identifiers."""
        return list(self._adapters.keys())

    def discover(
        self,
        query: DiscoveryQuery,
        sources: list[str] | None = None,
    ) -> DiscoveryResult:
        """Query selected (or all) adapters, deduplicate, filter, rank, and annotate composability."""
        selected = (
            [self._adapters[s] for s in sources if s in self._adapters]
            if sources
            else list(self._adapters.values())
        )

        requested_platforms = _requested_platforms(query)
        merged: dict[str, DiscoveryCandidate] = {}
        platform_statuses: dict[str, str] = {}
        filtered_unknown_count = 0
        errors: dict[str, str] = {}

        for adapter in selected:
            try:
                items = adapter.search(query)
            except Exception as exc:  # noqa: BLE001 - isolate adapter failure per source
                errors[adapter.adapter_id] = str(exc)
                continue

            for item in items:
                if query.license:
                    if not item.license or query.license.lower() != item.license.lower():
                        continue

                declared_plats = [p.strip().lower() for p in item.compatible_platforms if p and p.strip()]
                if not declared_plats:
                    if "compatible_platforms" not in item.unverified_fields:
                        item.unverified_fields.append("compatible_platforms")
                    compat_status = "unknown"
                elif requested_platforms:
                    compat_status = (
                        "compatible"
                        if any(req in declared_plats for req in requested_platforms)
                        else "incompatible"
                    )
                else:
                    compat_status = "compatible"

                if requested_platforms:
                    if compat_status == "incompatible":
                        continue
                    if compat_status == "unknown" and not query.include_unknown_platform:
                        filtered_unknown_count += 1
                        continue

                if item.id not in merged:
                    merged[item.id] = item
                    platform_statuses[item.id] = compat_status

        candidates = list(merged.values())
        annotate_composable_skills(candidates)

        adoptions = [a for c in candidates if (a := _extract_signal_pair(c)[0]) is not None]
        endorsements = [e for c in candidates if (e := _extract_signal_pair(c)[1]) is not None]
        max_adoption = max(adoptions) if adoptions else None
        max_endorsement = max(endorsements) if endorsements else None

        scores: dict[str, float] = {}
        for c in candidates:
            scores[c.id] = _popularity_score(
                c,
                max_adoption=max_adoption,
                max_endorsement=max_endorsement,
            )

        candidates.sort(
            key=lambda c: (-scores[c.id], c.name.lower(), c.source_adapter.lower(), c.id)
        )

        limited = candidates[: query.limit]
        # Keep unmeasured-popularity sources discoverable when high-volume sources would fill query.limit
        if query.limit >= 4 and len(candidates) > query.limit:
            included_ids = {c.id for c in limited}
            included_sources = {c.source_adapter for c in limited}
            unmeasured_missing = [
                c
                for c in candidates[query.limit :]
                if _extract_signal_pair(c) == (None, None) and c.source_adapter not in included_sources
            ]
            seen_missing_sources: set[str] = set()
            tail_replacements: list[DiscoveryCandidate] = []
            for cand in unmeasured_missing:
                if cand.source_adapter not in seen_missing_sources:
                    seen_missing_sources.add(cand.source_adapter)
                    tail_replacements.append(cand)
            max_reserved = max(1, query.limit // 4)
            tail_replacements = tail_replacements[:max_reserved]
            if tail_replacements:
                kept = limited[: query.limit - len(tail_replacements)]
                for rep in tail_replacements:
                    if rep.id not in included_ids:
                        kept.append(rep)
                limited = kept

        return DiscoveryResult(
            query=query,
            candidates=limited,
            errors=errors,
            popularity_scores={c.id: scores[c.id] for c in limited},
            platform_statuses={c.id: platform_statuses[c.id] for c in limited},
            filtered_unknown_platform_count=filtered_unknown_count,
        )
