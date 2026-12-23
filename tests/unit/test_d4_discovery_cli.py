"""Unit and CLI regression tests for E-Plus.2D (Discovery ranking, platform filtering, CLI completion)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from typer.testing import CliRunner

from uase.adapters import DiscoveryQuery
from uase.cli import REGISTERED_SOURCE_IDS, _build_discovery_service, app
from uase.core.config import UasePaths
from uase.core.models import DiscoveryCandidate, ResourceKind
from uase.modules.discovery import DiscoveryService, NEUTRAL_POPULARITY_SCORE, _popularity_score
from uase.modules.registry import SkillsRegistry


class _StubAdapter:
    def __init__(self, adapter_id: str, items: list[DiscoveryCandidate]) -> None:
        self.adapter_id = adapter_id
        self.display_name = adapter_id
        self._items = items

    def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
        return list(self._items)


def _cand(
    cid: str,
    name: str,
    source: str,
    *,
    popularity: dict | None = None,
    platforms: list[str] | None = None,
    kind: ResourceKind = ResourceKind.NATIVE_SKILL,
    raw_metadata: dict | None = None,
) -> DiscoveryCandidate:
    return DiscoveryCandidate(
        id=cid,
        name=name,
        description=f"{name} helper",
        resource_kind=kind,
        source_adapter=source,
        origin_url=f"https://example.com/{cid}",
        compatible_platforms=list(platforms) if platforms is not None else [],
        popularity=popularity if popularity is not None else {},
        raw_metadata=raw_metadata or {},
    )


def test_discovery_normalized_popularity_scoring_mixed_sources_and_ties() -> None:
    # 1. Hugging Face likes & downloads, GitHub stars & installs, MCP without metrics, mixed malformed
    gh_high = _cand("github:a", "alpha-gh", "github", popularity={"stars": 1200, "installs": 5000})
    hf_high = _cand("hf:b", "beta-hf", "huggingface", popularity={"likes": 1200, "downloads": 5000})
    skills_giant = _cand("skills_sh:c", "gamma-sh", "skills_sh", popularity={"installs": 2_000_000})
    gh_low = _cand("github:d", "delta-low", "github", popularity={"stars": 1})
    gh_zero = _cand("github:e", "epsilon-zero", "github", popularity={"stars": 0})
    mcp_unmeasured = _cand("mcp_registry:f", "zeta-mcp", "mcp_registry", kind=ResourceKind.MCP_SERVER)
    malformed = _cand(
        "github:g",
        "eta-bad",
        "github",
        popularity={"stars": -10, "likes": None, "downloads": "invalid", "installs": False},
    )

    svc = DiscoveryService([
        _StubAdapter("github", [gh_zero, malformed, gh_low, gh_high]),
        _StubAdapter("huggingface", [hf_high]),
        _StubAdapter("skills_sh", [skills_giant]),
        _StubAdapter("mcp_registry", [mcp_unmeasured]),
    ])
    res = svc.discover(DiscoveryQuery(keywords="helper", limit=15))

    # Bounded [0.0, 1.0] scores
    for c in res.candidates:
        s = res.popularity_scores[c.id]
        assert 0.0 <= s <= 1.0

    # GitHub & HuggingFace with equal normalized signals tie and break deterministically by (name, adapter, id)
    assert res.popularity_scores[gh_high.id] == res.popularity_scores[hf_high.id]
    idx_gh = [c.id for c in res.candidates].index(gh_high.id)
    idx_hf = [c.id for c in res.candidates].index(hf_high.id)
    assert idx_gh < idx_hf  # alpha-gh < beta-hf

    # Missing/malformed popularity stays neutral (0.5) rather than 0.0 and ranks above measured low/zero
    assert res.popularity_scores[mcp_unmeasured.id] == NEUTRAL_POPULARITY_SCORE
    assert res.popularity_scores[malformed.id] == NEUTRAL_POPULARITY_SCORE
    assert res.popularity_scores[gh_zero.id] == 0.0
    assert res.popularity_scores[mcp_unmeasured.id] > res.popularity_scores[gh_zero.id]

    # Giant single-dimension raw count (2,000,000 installs) stays bounded <= 1.0 and cannot erase unmeasured mcp_registry
    assert res.popularity_scores[skills_giant.id] <= 1.0
    assert mcp_unmeasured.id in {c.id for c in res.candidates}

    # Verify standalone _popularity_score handles negative/null/malformed safely
    assert _popularity_score(malformed) == NEUTRAL_POPULARITY_SCORE

    # Unmeasured source stays discoverable even when measured adapter returns many high-scoring items
    many_gh = [_cand(f"github:{i}", f"repo-{i:02d}", "github", popularity={"stars": 100 + i}) for i in range(10)]
    svc2 = DiscoveryService([
        _StubAdapter("github", many_gh),
        _StubAdapter("mcp_registry", [mcp_unmeasured]),
    ])
    res2 = svc2.discover(DiscoveryQuery(keywords="helper", limit=5))
    assert mcp_unmeasured.id in {c.id for c in res2.candidates}

    # Security findings/raw_metadata are untouched by popularity ranking
    flagged = _cand("github:sec", "popular-flagged", "github", popularity={"stars": 999999}, raw_metadata={"security_risk": "critical"})
    res_sec = DiscoveryService([_StubAdapter("github", [flagged])]).discover(DiscoveryQuery(keywords="flagged"))
    assert res_sec.candidates[0].raw_metadata["security_risk"] == "critical"


def test_discovery_platform_filtering_distinguishes_unknown_compatible_and_incompatible() -> None:
    explicit_agy = _cand("s1", "agy-only", "local_fs", platforms=["antigravity"])
    explicit_cursor = _cand("s2", "cursor-only", "local_fs", platforms=["cursor"])
    explicit_multi = _cand("s3", "multi-plat", "local_fs", platforms=["antigravity", "windsurf"])
    unknown_item = _cand("s4", "unknown-gh", "github", platforms=[])

    svc = DiscoveryService([
        _StubAdapter("local_fs", [explicit_agy, explicit_cursor, explicit_multi]),
        _StubAdapter("github", [unknown_item]),
    ])

    # 1. No platform filter: returns all items, explicitly marking unknown compatibility
    res_all = svc.discover(DiscoveryQuery(keywords="x"))
    assert {c.id for c in res_all.candidates} == {"s1", "s2", "s3", "s4"}
    assert res_all.platform_statuses["s1"] == "compatible"
    assert res_all.platform_statuses["s4"] == "unknown"
    assert "compatible_platforms" in next(c for c in res_all.candidates if c.id == "s4").unverified_fields

    # 2. Single explicit platform filter excludes incompatible AND unknown by default
    res_agy = svc.discover(DiscoveryQuery(keywords="x", platform="antigravity"))
    assert {c.id for c in res_agy.candidates} == {"s1", "s3"}
    assert res_agy.filtered_unknown_platform_count == 1
    assert all(res_agy.platform_statuses[c.id] == "compatible" for c in res_agy.candidates)

    # 3. Opt-in include_unknown_platform exposes unknown items explicitly as 'unknown', never 'compatible'
    res_with_unknown = svc.discover(
        DiscoveryQuery(keywords="x", platform="antigravity", include_unknown_platform=True)
    )
    assert {c.id for c in res_with_unknown.candidates} == {"s1", "s3", "s4"}
    assert res_with_unknown.platform_statuses["s4"] == "unknown"
    assert res_with_unknown.platform_statuses["s1"] == "compatible"

    # 4. Multiple requested platforms matches union of explicit platforms, still excludes incompatible/unknown
    res_multi = svc.discover(DiscoveryQuery(keywords="x", platforms=["cursor", "windsurf"]))
    assert {c.id for c in res_multi.candidates} == {"s2", "s3"}


def test_cli_discover_help_lists_all_eight_registered_sources() -> None:
    runner = CliRunner()
    help_res = runner.invoke(app, ["discover", "--help"])
    assert help_res.exit_code == 0

    registered = _build_discovery_service().adapter_ids
    assert len(registered) == 8
    assert tuple(registered) == REGISTERED_SOURCE_IDS
    normalized = " ".join(help_res.stdout.split())
    for source_id in registered:
        assert source_id in normalized

    bad_src = runner.invoke(app, ["discover", "python", "--sources", "nonexistent_adapter"])
    assert bad_src.exit_code == 2
    assert "Unknown source adapter" in bad_src.stdout


def test_cli_registry_tag_archive_export_import_edit_diff_and_creator_commands(tmp_path: Path) -> None:
    runner = CliRunner()
    data_dir = tmp_path / "cli_data"
    skill_dir = tmp_path / "sample-skill"
    skill_dir.mkdir()
    orig_skill_md = (
        "---\nname: sample-skill\ndescription: Use when running CLI tests.\nlicense: MIT\n---\n"
        "# Sample Skill\n1. Run check.\n"
    )
    (skill_dir / "SKILL.md").write_text(orig_skill_md, encoding="utf-8")

    # 1. Registry add -> tag -> archive -> unarchive
    add_res = runner.invoke(app, ["registry", "add", str(skill_dir), "--data-dir", str(data_dir)])
    assert add_res.exit_code == 0, add_res.stdout

    tag_res = runner.invoke(
        app,
        ["registry", "tag", "sample-skill", "--tags", "cli,qa,portable", "--data-dir", str(data_dir), "--json"],
    )
    assert tag_res.exit_code == 0, tag_res.stdout
    assert json.loads(tag_res.stdout)["tags"] == ["cli", "portable", "qa"]

    bad_tag = runner.invoke(
        app, ["registry", "tag", "sample-skill", "--tags", " , ", "--data-dir", str(data_dir)]
    )
    assert bad_tag.exit_code == 2

    arch_res = runner.invoke(
        app, ["registry", "archive", "sample-skill", "--data-dir", str(data_dir), "--json"]
    )
    assert arch_res.exit_code == 0 and json.loads(arch_res.stdout)["archived"] is True

    unarch_res = runner.invoke(
        app, ["registry", "archive", "sample-skill", "--unarchive", "--data-dir", str(data_dir), "--json"]
    )
    assert unarch_res.exit_code == 0 and json.loads(unarch_res.stdout)["archived"] is False

    # 2. Registry export -> conflict protection -> portable check -> import duplicate block & overwrite
    bundle_zip = tmp_path / "sample.bundle.zip"
    exp_res = runner.invoke(
        app, ["registry", "export", "sample-skill", str(bundle_zip), "--data-dir", str(data_dir)]
    )
    assert exp_res.exit_code == 0 and bundle_zip.is_file()

    # Exporting to existing file without --overwrite must be blocked cleanly
    exp_conflict = runner.invoke(
        app, ["registry", "export", "sample-skill", str(bundle_zip), "--data-dir", str(data_dir)]
    )
    assert exp_conflict.exit_code == 2

    with zipfile.ZipFile(bundle_zip, "r") as zf:
        exported_manifest = json.loads(zf.read("uase-manifest.json").decode("utf-8"))
        assert exported_manifest["storage_path"] is None

    # Import into same registry fails by default (overwrite=False), succeeds into fresh registry or with --overwrite
    imp_dup = runner.invoke(
        app, ["registry", "import", str(bundle_zip), "--data-dir", str(data_dir)]
    )
    assert imp_dup.exit_code == 2

    data_dir_2 = tmp_path / "cli_data_2"
    imp_ok = runner.invoke(
        app, ["registry", "import", str(bundle_zip), "--data-dir", str(data_dir_2), "--json"]
    )
    assert imp_ok.exit_code == 0, imp_ok.stdout
    assert json.loads(imp_ok.stdout)["id"] == "sample-skill"

    # Tampered bundle rejected by CLI import
    tampered = tmp_path / "tampered.bundle.zip"
    with zipfile.ZipFile(bundle_zip, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "skill/SKILL.md":
                data += b"\nInjected line\n"
            zout.writestr(info.filename, data)
    imp_tampered = runner.invoke(
        app, ["registry", "import", str(tampered), "--data-dir", str(tmp_path / "cli_data_3")]
    )
    assert imp_tampered.exit_code == 2

    # 3. Edit diff is strictly read-only
    skill_v2 = tmp_path / "sample-skill-v2"
    skill_v2.mkdir()
    v2_md = orig_skill_md + "2. Verify output.\n"
    (skill_v2 / "SKILL.md").write_text(v2_md, encoding="utf-8")

    diff_res = runner.invoke(app, ["edit", "diff", str(skill_dir), str(skill_v2), "--json"])
    assert diff_res.exit_code == 0, diff_res.stdout
    diff_payload = json.loads(diff_res.stdout)
    assert diff_payload["modified_files"] == ["SKILL.md"]
    assert "2. Verify output." in diff_payload["unified_diffs"]["SKILL.md"]
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == orig_skill_md
    assert (skill_v2 / "SKILL.md").read_text(encoding="utf-8") == v2_md

    # 4. Creator from-docs & from-workflow + help checks
    doc_file = tmp_path / "guide.md"
    doc_file.write_text("# CLI Guide\n1. Validate config.\n2. Run check.\n", encoding="utf-8")
    out_created = tmp_path / "created_out"

    from_docs = runner.invoke(
        app,
        [
            "create",
            "from-docs",
            "doc-skill",
            "--goal",
            "Apply CLI guide instructions",
            "--doc",
            str(doc_file),
            "--out",
            str(out_created),
            "--json",
        ],
    )
    assert from_docs.exit_code == 0, from_docs.stdout
    assert json.loads(from_docs.stdout)["valid"] is True
    assert (out_created / "doc-skill" / "SKILL.md").is_file()

    wf_file = tmp_path / "ci.yml"
    wf_file.write_text("name: CI\njobs:\n  test:\n    steps:\n      - name: Run pytest\n        run: pytest\n", encoding="utf-8")
    from_wf = runner.invoke(
        app,
        ["create", "from-workflow", str(wf_file), "--out", str(out_created), "--json"],
    )
    assert from_wf.exit_code == 0, from_wf.stdout
    assert json.loads(from_wf.stdout)["valid"] is True
    assert (out_created / "ci" / "SKILL.md").is_file()

    # Check --help output for all new subcommands
    for args in (
        ["registry", "tag", "--help"],
        ["registry", "archive", "--help"],
        ["registry", "export", "--help"],
        ["registry", "import", "--help"],
        ["edit", "diff", "--help"],
        ["create", "from-docs", "--help"],
        ["create", "from-workflow", "--help"],
    ):
        h = runner.invoke(app, args)
        assert h.exit_code == 0, f"--help failed for {args}"

    # Verify forbidden commands were NOT added
    reg_help = runner.invoke(app, ["registry", "--help"])
    assert "relate" not in reg_help.stdout
    edit_help = runner.invoke(app, ["edit", "--help"])
    for forbidden in ("propose", "merge", "split"):
        assert forbidden not in edit_help.stdout


def test_cli_discover_platform_filter_json_and_backward_compatibility(
    monkeypatch,
) -> None:
    runner = CliRunner()
    agy = _cand("s1", "agy-helper", "github", platforms=["antigravity"], popularity={"stars": 100})
    unknown = _cand("s2", "unverified-helper", "github", platforms=[], popularity={"stars": 500})
    stub_svc = DiscoveryService([_StubAdapter("github", [agy, unknown])])

    monkeypatch.setattr("uase.cli._build_discovery_service", lambda **kw: stub_svc)

    # Strict default: unknown excluded and reported cleanly
    strict_res = runner.invoke(
        app, ["discover", "helper", "--sources", "github", "--platform", "antigravity", "--json"]
    )
    assert strict_res.exit_code == 0, strict_res.stdout
    strict_data = json.loads(strict_res.stdout)
    assert [c["id"] for c in strict_data["candidates"]] == ["s1"]
    assert strict_data["filtered_unknown_platform_count"] == 1
    assert strict_data["platform_statuses"] == {"s1": "compatible"}

    # Opt-in unknown inclusion exposes 'unknown' status accurately
    inc_res = runner.invoke(
        app,
        [
            "discover",
            "helper",
            "--sources",
            "github",
            "--platform",
            "antigravity",
            "--include-unknown-platform",
            "--json",
        ],
    )
    assert inc_res.exit_code == 0, inc_res.stdout
    inc_data = json.loads(inc_res.stdout)
    assert {c["id"] for c in inc_data["candidates"]} == {"s1", "s2"}
    assert inc_data["platform_statuses"] == {"s1": "compatible", "s2": "unknown"}

    # Legacy invocation without --platform keeps all results
    plain_res = runner.invoke(app, ["discover", "helper", "--json"])
    assert plain_res.exit_code == 0
    assert json.loads(plain_res.stdout)["count"] == 2
