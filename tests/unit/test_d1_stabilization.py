"""Stabilization edge-case tests for D1 Creator, Editor, Rollback, and GenerationProvider."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from uase.adapters.generators import (
    GeneratedSkillDraft,
    ModelEndpointGenerationProvider,
    SkillCreationRequest,
    TemplateGenerationProvider,
)
from uase.core.config import UasePaths
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.hashing import compute_tree_hash_v2
from uase.modules.creator import SkillCreator
from uase.modules.editor import SkillEditor
from uase.security.path_guard import PathSafetyError


def test_creator_rejects_invalid_inputs_and_traversal(tmp_path: Path) -> None:
    creator = SkillCreator()
    with pytest.raises(ValueError, match="name"):
        creator.from_prompt(name="   ", goal="Valid goal")
    with pytest.raises(ValueError, match="goal"):
        creator.from_prompt(name="valid-name", goal="   ")
    with pytest.raises(FileNotFoundError):
        creator.from_repository(tmp_path / "missing-repo")
    with pytest.raises(FileNotFoundError):
        creator.from_documentation([tmp_path / "missing.md"], name="x", goal="y")
    with pytest.raises(FileNotFoundError):
        creator.from_workflow(tmp_path / "missing.yml")

    draft = creator.from_prompt(
        name="!!!",
        goal="Inspect <script>alert(1)</script> safely",
        triggers=["handling <tags>"],
    )
    assert draft.name == "custom-skill"
    fm = parse_and_validate_frontmatter(draft.skill_md)
    assert fm.valid is True
    assert "<" not in fm.data["description"] and ">" not in fm.data["description"]
    assert draft.generation_mode == "offline_template"
    assert draft.quality_status == "unverified_draft"

    evil_draft = GeneratedSkillDraft(
        name="safe-name",
        skill_md="---\nname: safe-name\ndescription: Clean.\n---\n# Clean\n",
        references={"../../escape.md": "pwned"},
        provider_id="local_template",
    )
    with pytest.raises(PathSafetyError):
        creator.export_skill(evil_draft, tmp_path)


def test_template_provider_disambiguates_colliding_reference_slugs() -> None:
    provider = TemplateGenerationProvider()
    req = SkillCreationRequest(
        name="collision-check",
        mode="multi_source",
        goal="Verify reference slug collisions",
        context_sections={"API Guide": "First doc", "API-Guide": "Second doc"},
    )
    draft = provider.generate(req)
    assert set(draft.references.keys()) == {"api-guide.md", "api-guide-2.md"}
    assert "First doc" in draft.references["api-guide.md"]
    assert "Second doc" in draft.references["api-guide-2.md"]


def test_editor_merge_preserves_originals_and_resolves_resource_collisions(tmp_path: Path) -> None:
    editor = SkillEditor(UasePaths.resolve(tmp_path / "data"))

    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    for d, label in ((alpha, "alpha"), (beta, "beta")):
        (d / "references").mkdir(parents=True)
        (d / "scripts").mkdir(parents=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {label}\ndescription: Use for {label} tasks.\nlicense: MIT\n---\n\n"
            f"# {label}\n- Step common.\n- Step {label}.\n",
            encoding="utf-8",
        )
        (d / "references" / "guide.md").write_text(f"Guide from {label}\n", encoding="utf-8")
        (d / "scripts" / "run.py").write_text(f"print('{label}')\n", encoding="utf-8")

    alpha_hash_before = compute_tree_hash_v2(alpha)
    beta_hash_before = compute_tree_hash_v2(beta)

    with pytest.raises(ValueError, match="at least 2"):
        editor.merge_skills([alpha], tmp_path / "bad-merge", "bad-merge")

    merged_dir = tmp_path / "merged"
    outcome = editor.merge_skills([alpha, beta], merged_dir, "alpha-beta")
    assert outcome.analysis.verified_facts.frontmatter_valid is True
    assert compute_tree_hash_v2(alpha) == alpha_hash_before
    assert compute_tree_hash_v2(beta) == beta_hash_before

    assert (merged_dir / "references" / "guide.md").read_text(encoding="utf-8") == "Guide from alpha\n"
    assert (merged_dir / "references" / "beta_guide.md").read_text(encoding="utf-8") == "Guide from beta\n"
    assert (merged_dir / "scripts" / "run.py").read_text(encoding="utf-8") == "print('alpha')\n"
    assert (merged_dir / "scripts" / "beta_run.py").read_text(encoding="utf-8") == "print('beta')\n"

    with pytest.raises(FileExistsError):
        editor.merge_skills([alpha, beta], merged_dir, "alpha-beta")


def test_editor_rollback_detects_corrupted_snapshot(tmp_path: Path) -> None:
    editor = SkillEditor(UasePaths.resolve(tmp_path / "data"))
    skill = tmp_path / "my-skill"
    skill.mkdir()
    original_md = "---\nname: my-skill\ndescription: Original.\n---\n# Original\n"
    (skill / "SKILL.md").write_text(original_md, encoding="utf-8")
    snap = editor.create_snapshot(skill)

    # Modify destination after snapshot so we can prove corrupted rollback does not wipe it
    live_md = "---\nname: my-skill\ndescription: Live.\n---\n# Live Edit\n"
    (skill / "SKILL.md").write_text(live_md, encoding="utf-8")
    marker = skill / "keep-me.txt"
    marker.write_text("must remain intact", encoding="utf-8")

    (snap / "skill" / "SKILL.md").write_text("tampered", encoding="utf-8")

    with pytest.raises(RuntimeError, match="tree hash mismatch"):
        editor.rollback(snap)

    assert (skill / "SKILL.md").read_text(encoding="utf-8") == live_md
    assert marker.read_text(encoding="utf-8") == "must remain intact"

    with pytest.raises(ValueError, match="Invalid snapshot"):
        editor.rollback(tmp_path / "not-a-snapshot")


def test_editor_rollback_rejects_malformed_manifest_without_modifying_dest(tmp_path: Path) -> None:
    editor = SkillEditor(UasePaths.resolve(tmp_path / "data"))
    skill = tmp_path / "my-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: Original.\n---\n# Original\n",
        encoding="utf-8",
    )
    snap = editor.create_snapshot(skill)

    live_md = "---\nname: my-skill\ndescription: Live.\n---\n# Live Edit\n"
    (skill / "SKILL.md").write_text(live_md, encoding="utf-8")

    manifest_file = snap / "snapshot-manifest.json"
    manifest_file.write_text('{"original_path": "' + str(skill).replace("\\", "\\\\") + '", "tree_hash_v2": ""}', encoding="utf-8")

    with pytest.raises(ValueError, match="tree_hash_v2"):
        editor.rollback(snap)

    assert (skill / "SKILL.md").read_text(encoding="utf-8") == live_md


def test_editor_rollback_restores_valid_snapshot(tmp_path: Path) -> None:
    editor = SkillEditor(UasePaths.resolve(tmp_path / "data"))
    skill = tmp_path / "my-skill"
    skill.mkdir()
    original_md = "---\nname: my-skill\ndescription: Original.\n---\n# Original\n"
    (skill / "SKILL.md").write_text(original_md, encoding="utf-8")
    snap = editor.create_snapshot(skill)

    (skill / "SKILL.md").write_text("modified", encoding="utf-8")
    extra = skill / "extra.txt"
    extra.write_text("remove me on rollback", encoding="utf-8")

    restored = editor.rollback(snap)
    assert restored == skill.resolve()
    assert (skill / "SKILL.md").read_text(encoding="utf-8") == original_md
    assert not extra.exists()


def test_model_endpoint_provider_failures_and_secret_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sk-test-secret-token-99999"
    monkeypatch.setenv("UASE_TEST_KEY", secret)
    req = SkillCreationRequest(name="net-skill", mode="prompt", goal="Test resilient fallback")

    def timeout_transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"Timeout calling {request.url}", request=request)

    p_timeout = ModelEndpointGenerationProvider(
        endpoint_url=f"https://api.example.com/v1/chat?key={secret}",
        model="test-model",
        api_key_env="UASE_TEST_KEY",
        client=httpx.Client(transport=httpx.MockTransport(timeout_transport)),
    )
    d_timeout = p_timeout.generate(req)
    assert d_timeout.provider_id == "local_template"
    assert d_timeout.generation_mode == "model_assisted_fallback_to_offline"
    assert secret not in json.dumps(d_timeout.model_dump())

    def http_503_transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "capacity exhausted"})

    p_503 = ModelEndpointGenerationProvider(
        endpoint_url="https://api.example.com/v1/chat",
        model="test-model",
        api_key_env="UASE_TEST_KEY",
        client=httpx.Client(transport=httpx.MockTransport(http_503_transport)),
    )
    d_503 = p_503.generate(req)
    assert d_503.generation_mode == "model_assisted_fallback_to_offline"
    assert any("503" in w for w in d_503.warnings)
    assert secret not in json.dumps(d_503.model_dump())

    def bad_payload_transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "---js\nprocess.exit(1)\n---\n"}}]},
        )

    p_bad = ModelEndpointGenerationProvider(
        endpoint_url="https://api.example.com/v1/chat",
        model="test-model",
        api_key_env="UASE_TEST_KEY",
        client=httpx.Client(transport=httpx.MockTransport(bad_payload_transport)),
    )
    d_bad = p_bad.generate(req)
    assert d_bad.generation_mode == "model_assisted_fallback_to_offline"
    assert any("failed frontmatter validation" in w for w in d_bad.warnings)

    def valid_llm_transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "---\nname: net-skill\ndescription: Use when testing model-assisted draft.\n---\n# Net Skill\n"
                        }
                    }
                ]
            },
        )

    p_ok = ModelEndpointGenerationProvider(
        endpoint_url="https://api.example.com/v1/chat",
        model="mock-llm",
        api_key_env="UASE_TEST_KEY",
        client=httpx.Client(transport=httpx.MockTransport(valid_llm_transport)),
    )
    d_ok = p_ok.generate(req)
    assert d_ok.provider_id == "model_endpoint:mock-llm"
    assert d_ok.generation_mode == "model_assisted"
    assert d_ok.quality_status == "unverified_draft"
    assert secret not in json.dumps(d_ok.model_dump())
