"""YAML-safe SKILL.md frontmatter parser and validator (Windows CRLF & UTF-8 safe)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

ALLOWED_FRONTMATTER_KEYS = frozenset({
    "name",
    "description",
    "license",
    "allowed-tools",
    "metadata",
    "compatibility",
})

NAME_PATTERN = re.compile(r"^[a-z0-9-]+$")
FRONTMATTER_PATTERN = re.compile(r"^\ufeff?---([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)")


@dataclass
class FrontmatterResult:
    """Parsed frontmatter data, markdown body, and validation findings."""

    has_frontmatter: bool
    valid: bool
    data: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    errors: list[str] = field(default_factory=list)
    engine_tag: str = ""


def parse_and_validate_frontmatter(raw_text: str) -> FrontmatterResult:
    """Parse YAML frontmatter safely and validate against agentskills.io constraints."""
    match = FRONTMATTER_PATTERN.match(raw_text)
    if not match:
        return FrontmatterResult(
            has_frontmatter=False,
            valid=False,
            body=raw_text,
            errors=["No valid YAML frontmatter block found."],
        )

    engine_tag = (match.group(1) or "").strip().lower()
    if engine_tag in {"js", "javascript", "coffee", "python"}:
        return FrontmatterResult(
            has_frontmatter=True,
            valid=False,
            body=raw_text[match.end():],
            errors=[f"Unsupported executable frontmatter engine '---{engine_tag}' rejected."],
            engine_tag=engine_tag,
        )

    yaml_text = match.group(2)
    body = raw_text[match.end():]

    try:
        parsed = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        return FrontmatterResult(
            has_frontmatter=True,
            valid=False,
            body=body,
            errors=[f"Invalid YAML in frontmatter: {exc}"],
        )

    if not isinstance(parsed, dict):
        return FrontmatterResult(
            has_frontmatter=True,
            valid=False,
            body=body,
            errors=["Frontmatter must be a YAML mapping/dictionary."],
        )

    errors: list[str] = []
    unexpected = set(parsed.keys()) - ALLOWED_FRONTMATTER_KEYS
    if unexpected:
        errors.append(
            f"Unexpected frontmatter key(s): {', '.join(sorted(unexpected))}"
        )

    name = parsed.get("name")
    if name is None:
        errors.append("Missing required 'name' field in frontmatter.")
    elif not isinstance(name, str) or not name.strip():
        errors.append("'name' must be a non-empty string.")
    else:
        clean_name = name.strip()
        if not NAME_PATTERN.match(clean_name):
            errors.append(f"Name '{clean_name}' must be lowercase kebab-case [a-z0-9-].")
        if clean_name.startswith("-") or clean_name.endswith("-") or "--" in clean_name:
            errors.append(f"Name '{clean_name}' cannot start/end with '-' or contain '--'.")
        if len(clean_name) > 64:
            errors.append(f"Name exceeds 64 characters ({len(clean_name)}).")

    description = parsed.get("description")
    if description is None:
        errors.append("Missing required 'description' field in frontmatter.")
    elif not isinstance(description, str) or not description.strip():
        errors.append("'description' must be a non-empty string.")
    else:
        clean_desc = description.strip()
        if "<" in clean_desc or ">" in clean_desc:
            errors.append("Description cannot contain '<' or '>' characters.")
        if len(clean_desc) > 1024:
            errors.append(f"Description exceeds 1024 characters ({len(clean_desc)}).")

    compatibility = parsed.get("compatibility")
    if compatibility is not None:
        if not isinstance(compatibility, str):
            errors.append("'compatibility' must be a string.")
        elif len(compatibility) > 500:
            errors.append(f"Compatibility exceeds 500 characters ({len(compatibility)}).")

    if "metadata" in parsed:
        metadata = parsed.get("metadata")
        if metadata is None:
            parsed["metadata"] = {}
        elif not isinstance(metadata, dict):
            errors.append("'metadata' must be a YAML mapping/dictionary or null.")

    return FrontmatterResult(
        has_frontmatter=True,
        valid=len(errors) == 0,
        data=parsed,
        body=body,
        errors=errors,
        engine_tag=engine_tag,
    )
