"""Regression tests for Phase E Compatibility Hardening (Antigravity surfaces & Rule-vs-Skill conversion)."""

from __future__ import annotations

from pathlib import Path

import pytest

from uase.adapters.platforms import detect_antigravity_workspace
from uase.core.config import UasePaths
from uase.modules.compatibility import CompatibilityEngine, CompatibilityLevel
from uase.modules.installer import InstallSecurityError, SafeInstaller


def test_antigravity_surfaces_differentiated_accurately() -> None:
    engine = CompatibilityEngine()
    specs = {s.platform_id: s for s in engine.list_platforms()}

    assert {"antigravity", "antigravity_app", "antigravity_ide", "antigravity_cli"} <= set(specs)
    assert specs["antigravity_app"].global_skills_dir == ".gemini/config/skills"
    assert specs["antigravity_cli"].global_detect_dir == ".gemini/antigravity-cli"
    assert any("antigravity-cli/skills" in note for note in specs["antigravity_app"].unsupported_features)
    assert any("slash command" in specs["antigravity_cli"].discovery_mechanism.lower() for _ in [1])


def test_antigravity_24kb_body_limit_warning(tmp_path: Path) -> None:
    skill = tmp_path / "huge-skill"
    skill.mkdir()
    filler = "Line of instruction.\n" * 1300
    (skill / "SKILL.md").write_text(
        f"---\nname: huge-skill\ndescription: Use when testing size.\n---\n# Huge\n{filler}",
        encoding="utf-8",
    )
    assess = CompatibilityEngine().assess(skill, "antigravity_app")
    assert any("24,000 byte" in w for w in assess.warnings)


def test_rule_and_instruction_conversion_requires_review(tmp_path: Path) -> None:
    engine = CompatibilityEngine()
    installer = SafeInstaller(UasePaths.resolve(tmp_path / "data"))
    ws = tmp_path / "ws"
    ws.mkdir()

    for fname, extra in (
        ("AGENTS.md", "# Always-on repo rules\n- Use pytest.\n"),
        ("GEMINI.md", "# Gemini always-on rules\n- Stay concise.\n"),
        ("style.mdc", "---\ndescription: Style\nalwaysApply: true\nglobs: '*.py'\n---\n- Format code.\n"),
    ):
        src = tmp_path / fname
        src.write_text(extra, encoding="utf-8")

        assess = engine.assess(src, "antigravity")
        assert assess.level == CompatibilityLevel.SUPPORTED_WITH_CONVERSION
        assert assess.conversion_review is not None
        assert assess.conversion_review.needs_review is True
        assert assess.conversion_review.scope_changes

        # Preview highlights conversion review
        preview = installer.install(src, platform_id="antigravity", workspace=ws, dry_run=True)
        assert any("CONVERSION REVIEW REQUIRED" in n for n in preview.notes)

        # Applying without explicit review flag is blocked
        with pytest.raises(InstallSecurityError, match="needs_review=True"):
            installer.install(src, platform_id="antigravity", workspace=ws, dry_run=False)


def test_detect_antigravity_workspace_hierarchy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    nested = repo / "packages" / "sub"
    (repo / ".git").mkdir(parents=True)
    (repo / ".agents" / "skills").mkdir(parents=True)
    nested.mkdir(parents=True)

    info = detect_antigravity_workspace(nested)
    assert info["detected"] is True
    assert info["workspace_root"] == str(repo.resolve())
    assert info["marker"] == ".agents"
