"""Unit & integration tests for Module 3 (Creator) and Module 4 (Editor & Improver)."""

from __future__ import annotations

from pathlib import Path

import pytest

from uase.adapters.generators import (
    GenerationProvider,
    ModelEndpointGenerationProvider,
    TemplateGenerationProvider,
)
from uase.core.config import UasePaths
from uase.modules.creator import SkillCreator
from uase.modules.editor import SkillEditor, diff_skills


def test_creator_prompt_and_export_consistency(tmp_path: Path) -> None:
    creator = SkillCreator(provider=TemplateGenerationProvider())
    assert isinstance(creator.provider, GenerationProvider)

    draft = creator.from_prompt(
        name="SQL Migration Guard!",
        goal="Review SQL schema migrations for destructive changes",
        triggers=["reviewing SQL migrations", "altering database tables"],
        output_format="Markdown risk report",
    )
    res = creator.export_skill(draft, tmp_path)
    assert res.valid is True
    assert res.output_dir.name == "sql-migration-guard"
    assert (res.output_dir / "SKILL.md").is_file()
    assert (res.output_dir / "evals" / "evals.json").is_file()

    with pytest.raises(FileExistsError):
        creator.export_skill(draft, tmp_path, overwrite=False)


def test_creator_from_repo_docs_workflow_and_multi_source(tmp_path: Path) -> None:
    repo = tmp_path / "sample-repo"
    repo.mkdir()
    (repo / "README.md").write_text(
        "# Sample CLI\n\n## Usage\n1. Run `sample-cli check`.\n2. Inspect output.\n",
        encoding="utf-8",
    )
    (repo / "LICENSE").write_text(
        "MIT License\nPermission is hereby granted, free of charge...", encoding="utf-8"
    )
    (repo / "package.json").write_text(
        '{"name": "sample-cli", "dependencies": {"zod": "^3.0.0"}, "scripts": {"test": "vitest"}}',
        encoding="utf-8",
    )

    doc = tmp_path / "api-guide.md"
    doc.write_text("# API Guide\n\n- Authenticate via local profile.\n", encoding="utf-8")

    wf = tmp_path / "ci.yml"
    wf.write_text(
        "name: CI\njobs:\n  test:\n    steps:\n      - name: Run unit tests\n        run: pytest\n",
        encoding="utf-8",
    )

    creator = SkillCreator()
    repo_res = creator.export_skill(creator.from_repository(repo), tmp_path / "out_repo")
    assert repo_res.valid is True
    assert repo_res.analysis.verified_facts.declared_license == "MIT"

    doc_res = creator.export_skill(
        creator.from_documentation([doc], name="api-helper", goal="Use internal API guide"),
        tmp_path / "out_doc",
    )
    assert doc_res.valid is True
    assert "references/api-guide.md" in doc_res.analysis.verified_facts.files

    wf_res = creator.export_skill(creator.from_workflow(wf), tmp_path / "out_wf")
    assert wf_res.valid is True
    assert "[test] Run unit tests" in (wf_res.output_dir / "SKILL.md").read_text(encoding="utf-8")

    multi_res = creator.export_skill(
        creator.from_multi_source(
            name="combined-ops",
            goal="Combine repo, API doc, and CI workflow",
            repo_paths=[repo],
            doc_paths=[doc],
            workflow_paths=[wf],
        ),
        tmp_path / "out_multi",
    )
    assert multi_res.valid is True
    assert len(multi_res.draft.references) >= 3


def test_model_endpoint_provider_falls_back_cleanly_without_paid_api() -> None:
    provider = ModelEndpointGenerationProvider(endpoint_url=None, api_key_env="NON_EXISTENT_KEY_UASE")
    creator = SkillCreator(provider=provider)
    draft = creator.from_prompt(name="offline-test", goal="Work cleanly offline")
    assert draft.provider_id == "local_template"
    assert any("offline local_template" in w for w in draft.warnings)


def test_editor_optimize_diff_snapshot_and_rollback(tmp_path: Path) -> None:
    paths = UasePaths.resolve(tmp_path / "data")
    editor = SkillEditor(paths)

    skill_dir = tmp_path / "verbose-skill"
    skill_dir.mkdir()
    original_md = (
        "---\n"
        "name: verbose-skill\n"
        "description: Helps format logs.\n"
        "---\n\n"
        "# Verbose Skill\n\n"
        "- Validate input encoding.\n"
        "- Validate input encoding.\n"
        "- Emit JSON summary.\n"
    )
    (skill_dir / "SKILL.md").write_text(original_md, encoding="utf-8")

    proposals = editor.propose_edits(skill_dir)
    kinds = {p.kind for p in proposals}
    assert {"optimize_description", "deduplicate", "metadata_enrich"} <= kinds

    outcome = editor.optimize_skill(skill_dir, target_platforms=["antigravity", "cursor"])
    assert outcome.snapshot_dir is not None
    assert "SKILL.md" in outcome.diff.modified_files
    assert "--- a" not in outcome.diff.unified_diffs["SKILL.md"]
    assert "before/SKILL.md" in outcome.diff.unified_diffs["SKILL.md"]

    updated_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert updated_md.count("Validate input encoding.") == 1
    assert "Use this skill when" in updated_md

    restored = editor.rollback(outcome.snapshot_dir)
    assert restored == skill_dir.resolve()
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == original_md


def test_editor_split_and_merge_preserve_originals(tmp_path: Path) -> None:
    paths = UasePaths.resolve(tmp_path / "data")
    editor = SkillEditor(paths)

    big_skill = tmp_path / "big-skill"
    big_skill.mkdir()
    long_lines = "\n".join(f"- Rule {i}" for i in range(1, 15))
    (big_skill / "SKILL.md").write_text(
        f"---\nname: big-skill\ndescription: Use when handling big workflows.\n---\n\n"
        f"# Big Skill\n\n## Alpha Phase\n{long_lines}\n\n## Beta Phase\n{long_lines}\n",
        encoding="utf-8",
    )

    ref_outcomes = editor.split_skill(big_skill, strategy="extract_references", min_section_lines=5)
    assert len(ref_outcomes) == 1
    assert (big_skill / "references" / "alpha-phase.md").is_file()
    assert ref_outcomes[0].analysis.verified_facts.broken_internal_links == []

    # Rollback to original before testing modular_skills split
    editor.rollback(ref_outcomes[0].snapshot_dir)
    mod_outcomes = editor.split_skill(
        big_skill, output_parent_dir=tmp_path / "modular", strategy="modular_skills"
    )
    assert len(mod_outcomes) == 2
    assert {o.target_dir.name for o in mod_outcomes} == {"big-skill-alpha-phase", "big-skill-beta-phase"}

    # Merge the two modular skills into a new directory without altering originals
    merged_dir = tmp_path / "merged-skill"
    merge_out = editor.merge_skills(
        [o.target_dir for o in mod_outcomes],
        output_dir=merged_dir,
        merged_name="unified-alpha-beta",
        license_id="MIT",
    )
    assert merge_out.analysis.verified_facts.frontmatter_valid is True
    merged_sources = merged_dir / "references" / "merged-sources.md"
    assert merged_sources.is_file()
    merged_text = merged_sources.read_text(encoding="utf-8")
    assert str(tmp_path) not in merged_text
    assert str(tmp_path.resolve()) not in merged_text
    assert "big-skill-alpha-phase" in merged_text
    assert diff_skills(mod_outcomes[0].target_dir, mod_outcomes[0].target_dir).modified_files == []
