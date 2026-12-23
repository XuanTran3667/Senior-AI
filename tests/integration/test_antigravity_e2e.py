"""Phase E End-to-End Antigravity Integration & Meta-Skill validation tests."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from uase.adapters import DiscoveryQuery
from uase.adapters.platforms import detect_antigravity_workspace, get_platform_adapter
from uase.adapters.runners import StaticRunner
from uase.adapters.sources.local_fs import LocalFsAdapter
from uase.cli import app
from uase.core.config import UasePaths
from uase.core.hashing import compute_tree_hash_v2
from uase.modules.analyzer import analyze_skill_directory
from uase.modules.compatibility import CompatibilityEngine, CompatibilityLevel
from uase.modules.creator import SkillCreator
from uase.modules.eval_viewer import write_static_eval_html
from uase.modules.installer import SafeInstaller
from uase.modules.testing import EvalStatus, TestingService


def test_antigravity_closed_loop_e2e_lifecycle(tmp_path: Path) -> None:
    """E2E: create -> analyze -> L1/L2 -> viewer -> compat -> preview -> install -> verify -> uninstall -> rollback."""
    ws = tmp_path / "agy_workspace"
    (ws / ".git").mkdir(parents=True)
    (ws / ".agents" / "skills").mkdir(parents=True)
    staging_src = tmp_path / "staging"
    data_dir = tmp_path / "uase_data"
    paths = UasePaths.resolve(data_dir)

    # 1. Create test skill via UASE
    creator = SkillCreator()
    draft = creator.from_prompt(
        name="agy-e2e-probe",
        goal="Inspect workspace pytest configuration and summarize test coverage rules",
        triggers=["checking pytest rules", "auditing test config"],
        license_id="MIT",
        platforms=["antigravity", "antigravity_app", "antigravity_ide"],
    )
    created = creator.export_skill(draft, staging_src)
    assert created.valid is True

    # 2. Analyze skill
    analysis = analyze_skill_directory(created.output_dir)
    assert analysis.verified_facts.frontmatter_valid is True
    assert analysis.security.passed is True

    # 3. Run L1 and L2 tests (plus static L3 check, ensuring status stays quality_reviewed)
    tester = TestingService()
    eval_report = tester.evaluate_all(created.output_dir, runner=StaticRunner())
    assert eval_report.l1_structural.passed is True
    assert eval_report.l2_quality is not None and eval_report.l2_quality.passed is True
    assert eval_report.status == EvalStatus.QUALITY_REVIEWED

    # 4. Generate static Evaluation HTML report
    html_report = write_static_eval_html(eval_report, tmp_path / "eval_review.html")
    assert html_report.is_file()
    assert "agy-e2e-probe" in html_report.read_text(encoding="utf-8")

    # 5. Check compatibility with Antigravity App/IDE/CLI
    compat = CompatibilityEngine()
    for surface in ("antigravity", "antigravity_app", "antigravity_ide", "antigravity_cli"):
        assess = compat.assess(created.output_dir, surface)
        assert assess.level == CompatibilityLevel.NATIVE_SUPPORTED

    # 6. Preview installation (dry-run)
    installer = SafeInstaller(paths)
    preview = installer.install(
        created.output_dir, platform_id="antigravity", scope="project", workspace=ws, dry_run=True
    )
    assert preview.dry_run is True
    assert not (ws / ".agents" / "skills" / "agy-e2e-probe").exists()

    # 7. Install into workspace-specific .agents/skills/
    install_res = installer.install(
        created.output_dir, platform_id="antigravity", scope="project", workspace=ws, dry_run=False
    )
    installed_dir = Path(install_res.target_path)
    assert installed_dir == (ws / ".agents" / "skills" / "agy-e2e-probe").resolve()

    # 8. Verify installed files and .uase-install-manifest.json
    assert (installed_dir / ".uase-install-manifest.json").is_file()
    assert install_res.verification is not None and install_res.verification.verified is True
    v1_hash = compute_tree_hash_v2(installed_dir)

    # 9. Verify Antigravity workspace discovery & LocalFsAdapter detection
    ws_detect = detect_antigravity_workspace(ws)
    assert ws_detect["detected"] is True
    assert ws_detect["skills_dir"] == str((ws / ".agents" / "skills").resolve())
    adapter = get_platform_adapter("antigravity")
    assert adapter.detect_platform(ws).installed_detected is True
    local_hits = LocalFsAdapter(roots=[ws / ".agents" / "skills"]).search(
        DiscoveryQuery(keywords="agy-e2e-probe")
    )
    assert len(local_hits) == 1 and local_hits[0].name == "agy-e2e-probe"

    # 10. Test backup-and-replace + rollback to v1
    (created.output_dir / "references").mkdir(exist_ok=True)
    (created.output_dir / "references" / "v2-extra.md").write_text("v2\n", encoding="utf-8")
    replace_res = installer.install(
        created.output_dir,
        platform_id="antigravity",
        scope="project",
        workspace=ws,
        dry_run=False,
        conflict_policy="backup_and_replace",
    )
    assert (installed_dir / "references" / "v2-extra.md").is_file()
    rb_res = installer.rollback(Path(replace_res.backup_path))
    assert rb_res.verification is not None and rb_res.verification.verified is True
    assert compute_tree_hash_v2(installed_dir) == v1_hash

    # 11. Test uninstall preserves unmanaged file inside installed skill folder
    unmanaged = installed_dir / "local-user-note.txt"
    unmanaged.write_text("do not delete", encoding="utf-8")
    un_res = installer.uninstall(installed_dir, platform_id="antigravity")
    assert "local-user-note.txt" in un_res.preserved_unmanaged_files
    assert unmanaged.is_file()
    assert not (installed_dir / "SKILL.md").exists()


def test_workspace_uase_manager_meta_skill_is_valid_and_cli_consistent() -> None:
    """Validate the workspace .agents/skills/uase-manager Meta-Skill against Antigravity & UASE rules."""
    repo_root = Path(__file__).resolve().parents[2]
    meta_dir = repo_root / ".agents" / "skills" / "uase-manager"
    assert meta_dir.is_dir()

    analysis = analyze_skill_directory(meta_dir)
    assert analysis.verified_facts.has_skill_md is True
    assert analysis.verified_facts.frontmatter_valid is True
    assert analysis.verified_facts.broken_internal_links == []
    assert analysis.security.passed is True
    assert (meta_dir / "SKILL.md").stat().st_size < 24_000

    eval_report = TestingService().evaluate_all(meta_dir, runner=StaticRunner())
    assert eval_report.l1_structural.passed is True
    assert eval_report.l2_quality is not None and eval_report.l2_quality.passed is True

    for surface in ("antigravity", "antigravity_app", "antigravity_ide", "antigravity_cli"):
        assert CompatibilityEngine().assess(meta_dir, surface).level == CompatibilityLevel.NATIVE_SUPPORTED

    # Verify every top-level command group referenced in uase-manager actually exists in CLI
    runner = CliRunner()
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    for cmd_group in ("discover", "analyze", "create", "edit", "test", "compatibility", "install", "registry", "update"):
        assert cmd_group in help_res.stdout
