"""SPDX license identification and compatibility risk classification."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

PERMISSIVE_LICENSES = frozenset({
    "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "Unlicense", "CC0-1.0",
})
WEAK_COPYLEFT_LICENSES = frozenset({"MPL-2.0", "LGPL-2.1", "LGPL-3.0"})
STRONG_COPYLEFT_LICENSES = frozenset({"GPL-2.0", "GPL-3.0", "AGPL-3.0"})

LICENSE_SIGNATURES: list[tuple[str, tuple[str, ...]]] = [
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("MIT", ("mit license", "permission is hereby granted, free of charge")),
    ("BSD-3-Clause", ("redistribution and use in source and binary forms", "neither the name of")),
    ("BSD-2-Clause", ("redistribution and use in source and binary forms", "this software is provided by")),
    ("ISC", ("isc license", "permission to use, copy, modify, and/or distribute")),
    ("MPL-2.0", ("mozilla public license", "version 2.0")),
    ("AGPL-3.0", ("gnu affero general public license",)),
    ("GPL-3.0", ("gnu general public license", "version 3")),
    ("GPL-2.0", ("gnu general public license", "version 2")),
]


@dataclass(frozen=True)
class LicenseAssessment:
    """Verified license identifier and reuse classification."""

    spdx_id: str | None
    status: str  # permissive | weak_copyleft | strong_copyleft | unrecognized | missing
    source: str
    notes: str = ""
    parent_repo_license: str | None = None
    parent_repo_source: str | None = None
    scope: str = "none"  # skill_declared | parent_repo_inherited | both_match | conflict | none


def detect_license_from_text(text: str) -> str | None:
    """Identify common open-source licenses from LICENSE file text."""
    lower = text.lower()
    for spdx, tokens in LICENSE_SIGNATURES:
        if all(token in lower for token in tokens):
            return spdx
    return None


def classify_spdx(spdx_id: str | None, source: str) -> LicenseAssessment:
    """Classify an SPDX identifier into reuse risk categories."""
    if not spdx_id:
        return LicenseAssessment(
            spdx_id=None,
            status="missing",
            source=source,
            notes="No license declared; reuse terms are unverified.",
        )

    normalized = spdx_id.strip()
    if normalized in PERMISSIVE_LICENSES:
        return LicenseAssessment(spdx_id=normalized, status="permissive", source=source)
    if normalized in WEAK_COPYLEFT_LICENSES:
        return LicenseAssessment(spdx_id=normalized, status="weak_copyleft", source=source)
    if normalized in STRONG_COPYLEFT_LICENSES:
        return LicenseAssessment(
            spdx_id=normalized,
            status="strong_copyleft",
            source=source,
            notes="Strong copyleft license requires derivative compatibility checks.",
        )
    return LicenseAssessment(
        spdx_id=normalized,
        status="unrecognized",
        source=source,
        notes=f"Custom or non-standard license '{normalized}'; manual review recommended.",
    )


def _find_parent_repo_license(skill_dir: Path) -> tuple[str | None, str | None]:
    """Walk up ancestor directories (stopping at .git root or 4 levels) for repo-level license."""
    current = skill_dir.resolve()
    for depth, parent in enumerate(current.parents):
        if depth >= 4:
            break
        for candidate_name in ("LICENSE", "LICENSE.txt", "LICENSE.md"):
            candidate = parent / candidate_name
            if candidate.is_file():
                detected = detect_license_from_text(
                    candidate.read_text(encoding="utf-8", errors="replace")
                )
                if detected:
                    return detected, str(candidate)
        pkg_json = parent / "package.json"
        if pkg_json.is_file():
            try:
                data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
                lic = data.get("license")
                if isinstance(lic, str) and lic.strip():
                    return lic.strip(), str(pkg_json)
            except (ValueError, TypeError):
                pass
        if (parent / ".git").exists():
            break
    return None, None


def inspect_skill_license(skill_dir: Path, frontmatter_license: str | None = None) -> LicenseAssessment:
    """Inspect skill-level license (frontmatter / skill LICENSE) and parent repository license."""
    skill_spdx: str | None = None
    skill_source = "none"

    for candidate_name in ("LICENSE", "LICENSE.txt", "LICENSE.md"):
        candidate = skill_dir / candidate_name
        if candidate.is_file():
            detected = detect_license_from_text(candidate.read_text(encoding="utf-8", errors="replace"))
            skill_spdx = detected or (frontmatter_license.strip() if frontmatter_license else "CUSTOM")
            skill_source = candidate_name
            break

    if skill_spdx is None and frontmatter_license and frontmatter_license.strip():
        skill_spdx = frontmatter_license.strip()
        skill_source = "frontmatter"

    parent_spdx, parent_source = _find_parent_repo_license(skill_dir)

    if skill_spdx and parent_spdx:
        scope = "both_match" if skill_spdx.lower() == parent_spdx.lower() else "conflict"
        base = classify_spdx(skill_spdx, source=skill_source)
        note = base.notes
        if scope == "conflict":
            note = f"Skill declares '{skill_spdx}' ({skill_source}) while parent repo declares '{parent_spdx}' ({parent_source})."
        return LicenseAssessment(
            spdx_id=base.spdx_id,
            status=base.status,
            source=base.source,
            notes=note,
            parent_repo_license=parent_spdx,
            parent_repo_source=parent_source,
            scope=scope,
        )

    if skill_spdx:
        base = classify_spdx(skill_spdx, source=skill_source)
        return LicenseAssessment(
            spdx_id=base.spdx_id,
            status=base.status,
            source=base.source,
            notes=base.notes,
            scope="skill_declared",
        )

    if parent_spdx:
        base = classify_spdx(parent_spdx, source=f"parent_repo:{parent_source}")
        return LicenseAssessment(
            spdx_id=None,
            status="inherited_from_parent_repo",
            source="none",
            notes=f"No skill-level license declared; parent repository declares {parent_spdx} ({parent_source}).",
            parent_repo_license=parent_spdx,
            parent_repo_source=parent_source,
            scope="parent_repo_inherited",
        )

    return LicenseAssessment(
        spdx_id=None,
        status="missing",
        source="none",
        notes="No license declared at skill or parent repository level; reuse terms are unverified.",
        scope="none",
    )
