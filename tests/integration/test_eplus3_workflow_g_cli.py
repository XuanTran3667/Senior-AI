"""E-Plus.3 End-to-End Integration Tests — Workflow G (CLI & Workspace Meta-Skill)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sysconfig
from pathlib import Path

import httpx
from typer.testing import CliRunner

from uase.adapters import DiscoveryQuery
from uase.cli import REGISTERED_SOURCE_IDS, app
from uase.core.models import DiscoveryCandidate, ResourceKind
from uase.modules.compatibility import PLATFORM_SPECS
from uase.modules.discovery import DiscoveryService


def _make_cli_skill(base: Path, name: str = "cli-probe") -> Path:
    d = base / name
    (d / "references").mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        (
            f"---\n"
            f"name: {name}\n"
            f"description: Use this skill when verifying CLI lifecycle workflows.\n"
            f"license: MIT\n"
            f"metadata:\n"
            f"  version: \"1.0.0\"\n"
            f"---\n\n"
            f"# {name}\n\n"
            f"## Procedure\n"
            f"1. Read [notes](references/notes.md).\n"
            f"2. Emit structured JSON report.\n"
        ),
        encoding="utf-8",
    )
    (d / "references" / "notes.md").write_text("# Notes\nCLI test notes.\n", encoding="utf-8")
    return d


def test_workflow_g_full_cli_lifecycle_and_gates_e2e(tmp_path: Path, monkeypatch) -> None:
    """Workflow G: Full CLI lifecycle via CliRunner across all 9 command groups with data-dir isolation."""
    runner = CliRunner()
    data_dir = tmp_path / "cli_data"
    monkeypatch.setenv("UASE_DATA_DIR", str(data_dir))
    ws = tmp_path / "cli_ws"
    (ws / ".agents" / "skills").mkdir(parents=True)

    # 1. discover --json (stubbing network/service only, no live external HTTP calls)
    cand = DiscoveryCandidate(
        id="github:acme/cli-probe",
        name="cli-probe",
        description="CLI probe skill",
        resource_kind=ResourceKind.NATIVE_SKILL,
        source_adapter="github",
        origin_url="https://github.com/acme/cli-probe",
        compatible_platforms=["antigravity"],
        popularity={"stars": 42},
    )

    class _StubGitHub:
        adapter_id = "github"
        display_name = "GitHub"

        def search(self, query: DiscoveryQuery) -> list[DiscoveryCandidate]:
            return [cand]

    monkeypatch.setattr(
        "uase.cli._build_discovery_service",
        lambda **kw: DiscoveryService([_StubGitHub()]),
    )
    disc_res = runner.invoke(
        app,
        ["discover", "cli-probe", "--sources", "github", "--platform", "antigravity", "--json"],
    )
    assert disc_res.exit_code == 0, disc_res.stdout
    disc_json = json.loads(disc_res.stdout)
    assert disc_json["count"] == 1
    assert disc_json["platform_statuses"] == {"github:acme/cli-probe": "compatible"}
    monkeypatch.undo()

    # 2. create from-docs & from-workflow + from-prompt error handling
    doc = tmp_path / "doc.md"
    doc.write_text("# Doc\n1. Run check.\n", encoding="utf-8")
    wf = tmp_path / "wf.yml"
    wf.write_text("name: wf\njobs:\n  build:\n    steps:\n      - name: Lint\n        run: echo ok\n", encoding="utf-8")
    created_root = tmp_path / "created"

    c_doc = runner.invoke(
        app,
        ["create", "from-docs", "cli-doc-skill", "--goal", "Verify CLI docs skill", "--doc", str(doc), "--out", str(created_root), "--json"],
    )
    assert c_doc.exit_code == 0, c_doc.stdout
    assert json.loads(c_doc.stdout)["valid"] is True

    c_wf = runner.invoke(
        app,
        ["create", "from-workflow", str(wf), "--out", str(created_root), "--json"],
    )
    assert c_wf.exit_code == 0, c_wf.stdout
    assert json.loads(c_wf.stdout)["valid"] is True

    c_bad_prompt = runner.invoke(
        app,
        ["create", "from-prompt", "   ", "--goal", "Invalid blank name", "--out", str(created_root)],
    )
    assert c_bad_prompt.exit_code == 2

    skill_dir = _make_cli_skill(tmp_path / "skills_src", "cli-probe")

    # 3. analyze --json
    an_res = runner.invoke(app, ["analyze", str(skill_dir), "--json"])
    assert an_res.exit_code == 0, an_res.stdout
    an_json = json.loads(an_res.stdout)
    assert an_json["verified_facts"]["frontmatter_valid"] is True
    assert an_json["security"]["passed"] is True

    # 4. test run --runner static --html-out --json (subprocess without --approve-exec blocked)
    blocked_sub = runner.invoke(app, ["test", "run", str(skill_dir), "--runner", "subprocess"])
    assert blocked_sub.exit_code == 2

    html_out = tmp_path / "eval.html"
    test_res = runner.invoke(
        app,
        ["test", "run", str(skill_dir), "--runner", "static", "--html-out", str(html_out), "--json"],
    )
    assert test_res.exit_code == 0, test_res.stdout
    assert html_out.is_file()
    assert json.loads(test_res.stdout)["status"] == "quality_reviewed"

    # 5. edit optimize -> diff (read-only) -> rollback
    before_copy = tmp_path / "before_copy"
    before_copy.mkdir()
    orig_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    (before_copy / "SKILL.md").write_text(orig_text, encoding="utf-8")
    (before_copy / "references").mkdir()
    (before_copy / "references" / "notes.md").write_text("# Notes\nCLI test notes.\n", encoding="utf-8")

    opt_res = runner.invoke(app, ["edit", "optimize", str(skill_dir), "--data-dir", str(data_dir)])
    assert opt_res.exit_code == 0, opt_res.stdout
    opt_json = json.loads(opt_res.stdout)
    snap_dir = opt_json["snapshot_dir"]

    diff_res = runner.invoke(app, ["edit", "diff", str(before_copy), str(skill_dir), "--json"])
    assert diff_res.exit_code == 0, diff_res.stdout
    diff_json = json.loads(diff_res.stdout)
    assert "SKILL.md" in diff_json["modified_files"]
    assert (before_copy / "SKILL.md").read_text(encoding="utf-8") == orig_text

    rb_res = runner.invoke(app, ["edit", "rollback", snap_dir, "--target", str(skill_dir), "--data-dir", str(data_dir)])
    assert rb_res.exit_code == 0, rb_res.stdout
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == orig_text

    # Invalid edit optimize / rollback paths return clean exit_code=2 without raw tracebacks
    not_a_skill = tmp_path / "empty_not_skill"
    not_a_skill.mkdir()
    bad_opt = runner.invoke(app, ["edit", "optimize", str(not_a_skill), "--data-dir", str(data_dir)])
    assert bad_opt.exit_code == 2
    assert "Edit Blocked:" in bad_opt.stdout
    assert "Traceback" not in bad_opt.stdout

    bad_rb = runner.invoke(app, ["edit", "rollback", str(not_a_skill), "--data-dir", str(data_dir)])
    assert bad_rb.exit_code == 2
    assert "Rollback Blocked:" in bad_rb.stdout
    assert "Traceback" not in bad_rb.stdout

    # 6. compatibility matrix & check
    mat_res = runner.invoke(app, ["compatibility", "matrix", str(skill_dir), "--json"])
    assert mat_res.exit_code == 0, mat_res.stdout
    assert json.loads(mat_res.stdout)["assessments"]["antigravity"]["level"] == "native_supported"

    chk_res = runner.invoke(app, ["compatibility", "check", str(skill_dir), "--platform", "antigravity_app", "--json"])
    assert chk_res.exit_code == 0, chk_res.stdout
    assert json.loads(chk_res.stdout)["level"] == "native_supported"

    # 7. install preview -> apply (dry-run default vs --apply, global gate) -> verify -> uninstall
    prev_res = runner.invoke(
        app,
        ["install", "preview", str(skill_dir), "--platform", "antigravity", "--workspace", str(ws), "--data-dir", str(data_dir), "--json"],
    )
    assert prev_res.exit_code == 0, prev_res.stdout
    assert not (ws / ".agents" / "skills" / "cli-probe").exists()

    # Default apply without --apply stays dry-run!
    dry_apply = runner.invoke(
        app,
        ["install", "apply", str(skill_dir), "--platform", "antigravity", "--workspace", str(ws), "--data-dir", str(data_dir)],
    )
    assert dry_apply.exit_code == 0
    assert json.loads(dry_apply.stdout)["dry_run"] is True
    assert not (ws / ".agents" / "skills" / "cli-probe").exists()

    # Global without --allow-global blocked
    blk_global = runner.invoke(
        app,
        ["install", "apply", str(skill_dir), "--platform", "antigravity", "--scope", "global", "--apply", "--data-dir", str(data_dir)],
    )
    assert blk_global.exit_code == 2

    real_apply = runner.invoke(
        app,
        ["install", "apply", str(skill_dir), "--platform", "antigravity", "--workspace", str(ws), "--apply", "--data-dir", str(data_dir)],
    )
    assert real_apply.exit_code == 0, real_apply.stdout
    installed_dir = ws / ".agents" / "skills" / "cli-probe"
    assert installed_dir.is_dir()

    ver_res = runner.invoke(app, ["install", "verify", str(installed_dir), "--platform", "antigravity"])
    assert ver_res.exit_code == 0, ver_res.stdout
    assert json.loads(ver_res.stdout)["verified"] is True

    # Tamper installed file -> CLI verify MUST fail with exit_code=1
    saved_notes = (installed_dir / "references" / "notes.md").read_text(encoding="utf-8")
    (installed_dir / "references" / "notes.md").write_text("TAMPERED\n", encoding="utf-8")
    ver_bad = runner.invoke(app, ["install", "verify", str(installed_dir), "--platform", "antigravity"])
    assert ver_bad.exit_code == 1
    assert "references/notes.md" in json.loads(ver_bad.stdout)["mismatched_files"]
    (installed_dir / "references" / "notes.md").write_text(saved_notes, encoding="utf-8")

    un_res = runner.invoke(
        app,
        ["install", "uninstall", str(installed_dir), "--platform", "antigravity", "--data-dir", str(data_dir)],
    )
    assert un_res.exit_code == 0, un_res.stdout
    assert not installed_dir.exists()

    # 8. registry add -> search -> tag -> archive -> export -> import -> backup -> restore -> update check/report/history
    reg_add = runner.invoke(
        app,
        ["registry", "add", str(skill_dir), "--version", "1.0.0", "--url", skill_dir.as_uri(), "--tags", "cli", "--data-dir", str(data_dir)],
    )
    assert reg_add.exit_code == 0, reg_add.stdout

    upd_chk = runner.invoke(app, ["update", "check", "cli-probe", "--data-dir", str(data_dir)])
    assert upd_chk.exit_code == 0, upd_chk.stdout
    assert json.loads(upd_chk.stdout)[0]["recommendation"] == "up_to_date"

    upd_rep = runner.invoke(app, ["update", "report", "cli-probe", "--data-dir", str(data_dir)])
    assert upd_rep.exit_code == 0, upd_rep.stdout

    upd_hist = runner.invoke(app, ["update", "history", "cli-probe", "--data-dir", str(data_dir)])
    assert upd_hist.exit_code == 0, upd_hist.stdout
    assert len(json.loads(upd_hist.stdout)) == 1

    bk_zip = tmp_path / "cli_backup.zip"
    bk_res = runner.invoke(app, ["registry", "backup", "--dest", str(bk_zip), "--data-dir", str(data_dir)])
    assert bk_res.exit_code == 0 and bk_zip.is_file()

    # Tampered restore fails cleanly with non-zero exit code
    bad_bk = tmp_path / "bad_cli_backup.zip"
    bad_bk.write_bytes(b"not-a-zip")
    bad_restore = runner.invoke(app, ["registry", "restore", str(bad_bk), "--data-dir", str(tmp_path / "cli_data_bad")])
    assert bad_restore.exit_code != 0

    data_dir_restored = tmp_path / "cli_data_restored"
    rest_res = runner.invoke(app, ["registry", "restore", str(bk_zip), "--data-dir", str(data_dir_restored)])
    assert rest_res.exit_code == 0, rest_res.stdout

    srch_res = runner.invoke(app, ["registry", "search", "cli-probe", "--data-dir", str(data_dir_restored), "--json"])
    assert srch_res.exit_code == 0
    assert [x["id"] for x in json.loads(srch_res.stdout)] == ["cli-probe"]


def test_workflow_g_installed_uase_entrypoint_and_meta_skill_consistency(tmp_path: Path) -> None:
    """Verify the installed uase entry point in the active Python environment and .agents/skills/uase-manager consistency."""
    repo_root = Path(__file__).resolve().parents[2]
    # CI and local installations can use any virtualenv location on any OS.
    # Resolve the script for this interpreter instead of an assumed Windows .venv.
    uase_exe = Path(sysconfig.get_path("scripts")) / ("uase.exe" if os.name == "nt" else "uase")
    assert uase_exe.is_file(), f"Install the package using the active Python interpreter: {uase_exe}"

    # Run real installed uase subprocess checks on isolated tmp_path data_dir
    for args in (
        ["--help"],
        ["version"],
        ["registry", "search", "--data-dir", str(tmp_path / "exe_data"), "--json"],
    ):
        proc = subprocess.run([str(uase_exe), *args], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"uase {args} failed: {proc.stderr}\n{proc.stdout}"

    runner = CliRunner()
    for args in (
        ["discover", "--help"],
        ["create", "--help"],
        ["edit", "--help"],
        ["install", "--help"],
        ["registry", "backup", "--help"],
        ["registry", "import", "--help"],
        ["registry", "export", "--help"],
    ):
        h = runner.invoke(app, args)
        assert h.exit_code == 0, f"uase {args} failed: {h.stdout}"

    # Verify Meta-Skill remains workspace-only & matches actual CLI commands, flags, sources, and platforms
    meta_dir = repo_root / ".agents" / "skills" / "uase-manager"
    skill_md_text = (meta_dir / "SKILL.md").read_text(encoding="utf-8")
    cli_ref_text = (meta_dir / "references" / "cli-reference.md").read_text(encoding="utf-8")

    # Workspace-only safety checks
    assert not (repo_root / "skills.json").exists()
    assert "--scope project" in skill_md_text
    assert "--allow-global" in skill_md_text
    assert "--allow-flagged" in cli_ref_text
    assert "--allow-hash-mismatch" in cli_ref_text
    # Ensure SKILL.md never instructs automatic unsafe import override flags
    assert "--allow-hash-mismatch" not in skill_md_text
    assert "--allow-flagged" not in skill_md_text

    # Every documented source ID and platform ID in cli-reference.md matches actual code
    for src_id in REGISTERED_SOURCE_IDS:
        assert src_id in cli_ref_text
    for plat_id in PLATFORM_SPECS:
        assert plat_id in cli_ref_text

    # Every `uase <group> [<subcommand>]` signature in cli-reference.md parses cleanly with `--help` in Typer
    runner = CliRunner()
    documented_cmds = set(re.findall(r"`uase ([a-z-]+(?: [a-z-]+)?)", cli_ref_text))
    assert documented_cmds
    for cmd_str in sorted(documented_cmds):
        parts = cmd_str.split()
        # Handle `uase update check` vs `uase discover`
        help_check = runner.invoke(app, [*parts, "--help"])
        assert help_check.exit_code == 0, f"Documented CLI command '{cmd_str}' failed --help: {help_check.stdout}"
