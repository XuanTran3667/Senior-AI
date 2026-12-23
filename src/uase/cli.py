"""Unified CLI for Universal AI Skills Ecosystem (UASE)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from uase import __version__
from uase.adapters import DiscoveryQuery
from uase.adapters.runners import HandoffRunner, StaticRunner, SubprocessRunner, SubprocessSecurityError
from uase.adapters.sources.awesome_web import AwesomeWebAdapter
from uase.adapters.sources.github import GitHubAdapter
from uase.adapters.sources.gitlab import GitLabAdapter
from uase.adapters.sources.huggingface import HuggingFaceAdapter
from uase.adapters.sources.local_fs import LocalFsAdapter
from uase.adapters.sources.mcp_registry import McpRegistryAdapter
from uase.adapters.sources.skills_sh import SkillsShAdapter
from uase.adapters.sources.well_known import WellKnownAdapter
from uase.core.config import UasePaths
from uase.core.models import RegistryEntry, ResourceKind
from uase.modules.analyzer import analyze_skill_directory
from uase.modules.compatibility import CompatibilityEngine
from uase.modules.creator import SkillCreator
from uase.modules.discovery import DiscoveryService
from uase.modules.editor import SkillEditor, diff_skills
from uase.modules.eval_viewer import write_static_eval_html
from uase.modules.installer import InstallSecurityError, SafeInstaller
from uase.modules.monitor import UpdateChecker, UpdateHistoryStore
from uase.modules.registry import RegistrySecurityError, SkillsRegistry
from uase.modules.testing import TestingService
from uase.security.path_guard import PathSafetyError

app = typer.Typer(
    name="uase",
    help="Universal AI Skills Ecosystem — Discovery, Analysis, Registry & Management CLI.",
    no_args_is_help=True,
)
registry_app = typer.Typer(help="Manage the local UASE Skills Registry.", no_args_is_help=True)
create_app = typer.Typer(help="Create new Skills from prompts, repos, docs, or workflows.", no_args_is_help=True)
edit_app = typer.Typer(help="Optimize, diff, and rollback existing Skills.", no_args_is_help=True)
test_app = typer.Typer(help="Run 4-tier testing, evaluation, and static HTML viewer.", no_args_is_help=True)
compat_app = typer.Typer(help="Check AI platform compatibility and view the matrix.", no_args_is_help=True)
install_app = typer.Typer(help="Safely preview, install, verify, uninstall, and rollback Skills.", no_args_is_help=True)
update_app = typer.Typer(help="Check non-destructively for Skill updates and inspect history.", no_args_is_help=True)
app.add_typer(registry_app, name="registry")
app.add_typer(create_app, name="create")
app.add_typer(edit_app, name="edit")
app.add_typer(test_app, name="test")
app.add_typer(compat_app, name="compatibility")
app.add_typer(install_app, name="install")
app.add_typer(update_app, name="update")

console = Console()


DISCOVERY_ADAPTER_CLASSES = (
    SkillsShAdapter,
    GitHubAdapter,
    HuggingFaceAdapter,
    GitLabAdapter,
    McpRegistryAdapter,
    AwesomeWebAdapter,
    WellKnownAdapter,
    LocalFsAdapter,
)
REGISTERED_SOURCE_IDS: tuple[str, ...] = tuple(cls.adapter_id for cls in DISCOVERY_ADAPTER_CLASSES)


def _build_discovery_service(
    local_roots: list[Path] | None = None,
    well_known_urls: list[str] | None = None,
) -> DiscoveryService:
    adapters = []
    for cls in DISCOVERY_ADAPTER_CLASSES:
        if cls is WellKnownAdapter:
            adapters.append(WellKnownAdapter(endpoints=well_known_urls or []))
        elif cls is LocalFsAdapter:
            adapters.append(LocalFsAdapter(roots=local_roots or [Path.cwd()]))
        else:
            adapters.append(cls())
    return DiscoveryService(adapters=adapters)


@app.command("version")
def version_cmd() -> None:
    """Show UASE version."""
    typer.echo(f"uase {__version__}")


@app.command("discover")
def discover_cmd(
    query: str = typer.Argument(..., help="Keywords to search for."),
    sources: Optional[str] = typer.Option(
        None,
        "--sources",
        help=f"Comma-separated adapter IDs: {', '.join(REGISTERED_SOURCE_IDS)}.",
    ),
    kind: Optional[ResourceKind] = typer.Option(None, "--kind", help="Filter by resource kind."),
    platform: Optional[list[str]] = typer.Option(
        None,
        "--platform",
        help="Filter by target platform ID (repeatable or comma-separated).",
    ),
    include_unknown_platform: bool = typer.Option(
        False,
        "--include-unknown-platform",
        help="Include results with unknown/empty compatibility when --platform is set.",
    ),
    language: Optional[str] = typer.Option(None, "--language", help="Filter by programming language (GitHub)."),
    license_id: Optional[str] = typer.Option(None, "--license", help="Filter by SPDX license ID."),
    well_known_url: Optional[list[str]] = typer.Option(None, "--well-known", help="Base URL for /.well-known/agent-skills discovery."),
    limit: int = typer.Option(15, "--limit", min=1, max=50, help="Max results to return."),
    json_output: bool = typer.Option(False, "--json", help="Print structured JSON output."),
) -> None:
    """Discover skills and related AI resources across integrated sources."""
    service = _build_discovery_service(well_known_urls=well_known_url)
    selected_sources = [s.strip() for s in sources.split(",") if s.strip()] if sources else None
    if selected_sources:
        unknown_sources = [s for s in selected_sources if s not in service.adapter_ids]
        if unknown_sources:
            console.print(
                f"[red]Unknown source adapter(s):[/red] {', '.join(unknown_sources)}. "
                f"Supported: {', '.join(service.adapter_ids)}"
            )
            raise typer.Exit(code=2)

    parsed_platforms: list[str] = []
    for p_item in platform or []:
        for part in p_item.split(","):
            if part.strip():
                parsed_platforms.append(part.strip())

    dq = DiscoveryQuery(
        keywords=query,
        platforms=parsed_platforms,
        include_unknown_platform=include_unknown_platform,
        language=language,
        license=license_id,
        resource_kinds=[kind] if kind else [],
        limit=limit,
    )
    result = service.discover(dq, sources=selected_sources)

    if json_output:
        payload = {
            "count": len(result.candidates),
            "filtered_unknown_platform_count": result.filtered_unknown_platform_count,
            "errors": result.errors,
            "popularity_scores": result.popularity_scores,
            "platform_statuses": result.platform_statuses,
            "candidates": [c.model_dump() for c in result.candidates],
        }
        typer.echo(json.dumps(payload, indent=2))
        return

    table = Table(title=f"Discovery Results for '{query}'")
    table.add_column("Name", style="cyan")
    table.add_column("Kind", style="magenta")
    table.add_column("Source", style="green")
    table.add_column("Platform Compat")
    table.add_column("License")
    table.add_column("Status")
    table.add_column("URL")

    for c in result.candidates:
        table.add_row(
            c.name,
            c.resource_kind.value,
            c.source_adapter,
            result.platform_statuses.get(c.id, "unknown"),
            c.license or "unverified",
            c.maintenance_status.value,
            c.origin_url,
        )
    console.print(table)
    if result.filtered_unknown_platform_count:
        console.print(
            f"[dim]Excluded {result.filtered_unknown_platform_count} item(s) with unknown platform compatibility "
            "(pass --include-unknown-platform to display them).[/dim]"
        )
    if result.errors:
        console.print(f"[yellow]Adapter warnings:[/yellow] {result.errors}")


@app.command("analyze")
def analyze_cmd(
    skill_path: Path = typer.Argument(..., exists=True, file_okay=False, help="Local path to skill folder."),
    json_output: bool = typer.Option(False, "--json", help="Print structured JSON report."),
) -> None:
    """Analyze a local skill directory (facts, assessments, unverified claims, and Zero-Trust security scan)."""
    report = analyze_skill_directory(skill_path)
    if json_output:
        typer.echo(report.model_dump_json(indent=2))
        return

    facts = report.verified_facts
    assess = report.assessments
    console.rule(f"[bold cyan]Analysis: {report.skill_name}[/bold cyan]")
    console.print(f"[bold]Resource Kind:[/bold] {report.resource_kind.value}")
    console.print(f"[bold]Verified Frontmatter Valid:[/bold] {facts.frontmatter_valid} (lines: {facts.skill_md_lines})")
    if facts.frontmatter_errors:
        console.print(f"[red]Frontmatter Errors:[/red] {facts.frontmatter_errors}")
    console.print(
        f"[bold]Skill License:[/bold] {facts.declared_license or 'none'} ({facts.license_status}, scope={facts.license_scope})"
    )
    if facts.parent_repo_license:
        console.print(
            f"[bold]Parent Repo License:[/bold] {facts.parent_repo_license} ({facts.parent_repo_license_source})"
        )
    console.print(f"[bold]Tree Hash (v2):[/bold] {facts.tree_hash_v2}")
    console.print(
        f"[bold]Security ({report.security.scan_scope}):[/bold] {report.security.risk_level} "
        f"(passed={report.security.passed}, findings={len(report.security.findings)})"
    )
    console.print(
        f"[dim]Untested Security Layers:[/dim] {', '.join(report.security.untested_layers)}"
    )
    for f in report.security.findings:
        console.print(f"  - [{f.severity.value}] {f.rule_id} ({f.file_path}:{f.line_number or '-'}) {f.description}")
    console.print(
        f"[bold]Heuristic Scores:[/bold] clarity={assess.instruction_clarity_score}/10, "
        f"reusability={assess.reusability_score}/10, tech={assess.technical_quality_score}/10"
    )
    if assess.improvement_suggestions:
        console.print("[bold]Suggestions:[/bold]")
        for s in assess.improvement_suggestions:
            console.print(f"  * {s}")
    console.print("[bold]Unverified Claims:[/bold]")
    for u in report.unverified_claims:
        console.print(f"  ? {u}")


@registry_app.command("add")
def registry_add_cmd(
    skill_path: Path = typer.Argument(..., exists=True, file_okay=False, help="Path to skill directory."),
    skill_id: Optional[str] = typer.Option(None, "--id", help="Unique registry ID (defaults to skill directory/frontmatter name)."),
    version: str = typer.Option("0.1.0", "--version", help="Skill version."),
    source: str = typer.Option("local", "--source", help="Origin source identifier."),
    source_url: Optional[str] = typer.Option(None, "--url", help="Origin URL."),
    category: str = typer.Option("general", "--category", help="Skill category."),
    tags: Optional[str] = typer.Option(None, "--tags", help="Comma-separated tags."),
    allow_flagged: bool = typer.Option(False, "--allow-flagged", help="Override security block (not recommended)."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir", help="Override registry data directory."),
) -> None:
    """Scan and register a skill directory into the local UASE Registry."""
    report = analyze_skill_directory(skill_path)
    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    resolved_id = skill_id or report.skill_name
    entry = RegistryEntry(
        id=resolved_id,
        name=report.skill_name,
        description=str(report.verified_facts.frontmatter_data.get("description") or ""),
        version=version,
        source=source,
        source_url=source_url,
        resource_kind=report.resource_kind,
        license=report.verified_facts.declared_license,
        compatible_platforms=list(report.assessments.compatibility_notes.keys()),
        tags=[t.strip() for t in tags.split(",") if t.strip()] if tags else [],
        category=category,
    )
    try:
        stored, _ = reg.register_skill_dir(skill_path, entry, allow_flagged=allow_flagged)
    except (RegistrySecurityError, ValueError) as exc:
        console.print(f"[red]Security Gate Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo(stored.model_dump_json(indent=2))


@registry_app.command("search")
def registry_search_cmd(
    query: str = typer.Argument("", help="Full-text search query."),
    category: Optional[str] = typer.Option(None, "--category"),
    tag: Optional[str] = typer.Option(None, "--tag"),
    include_archived: bool = typer.Option(False, "--include-archived"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Search skills stored in the local Registry."""
    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    items = reg.search(query=query, category=category, tag=tag, include_archived=include_archived)
    if json_output:
        typer.echo(json.dumps([i.model_dump() for i in items], indent=2))
        return
    table = Table(title="UASE Local Registry")
    table.add_column("ID", style="cyan")
    table.add_column("Version")
    table.add_column("Category")
    table.add_column("Security")
    table.add_column("Tags")
    for item in items:
        table.add_row(item.id, item.version, item.category, item.security_status, ", ".join(item.tags))
    console.print(table)


@registry_app.command("backup")
def registry_backup_cmd(
    dest: Optional[Path] = typer.Option(None, "--dest", help="Output zip path."),
    include_snapshots: bool = typer.Option(
        True,
        "--snapshots/--no-snapshots",
        help="Include edit and install recovery snapshots in backup.",
    ),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Create a zip backup of the local UASE stores."""
    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    archive = reg.backup(dest, include_snapshots=include_snapshots)
    typer.echo(str(archive))


@registry_app.command("restore")
def registry_restore_cmd(
    backup_zip: Path = typer.Argument(..., exists=True, dir_okay=False, help="Backup zip file to restore."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Restore the local Registry from a validated backup zip."""
    try:
        reg = SkillsRegistry(UasePaths.resolve(data_dir))
        reg.restore(backup_zip)
    except (FileNotFoundError, PathSafetyError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        console.print(f"[red]Restore Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo("Registry restored successfully.")


@registry_app.command("tag")
def registry_tag_cmd(
    skill_id: str = typer.Argument(..., help="Registered skill ID."),
    tags: str = typer.Option(..., "--tags", help="Comma-separated tags to set on the skill."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Update tags on a registered skill."""
    parsed_tags = [t.strip() for t in tags.split(",") if t.strip()]
    if not parsed_tags:
        console.print("[red]Invalid tags:[/red] Provide at least one non-empty tag.")
        raise typer.Exit(code=2)
    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    try:
        updated = reg.update_tags(skill_id, parsed_tags)
    except KeyError as exc:
        console.print(f"[red]Not Found:[/red] {exc}")
        raise typer.Exit(code=1)
    if json_output:
        typer.echo(updated.model_dump_json(indent=2))
        return
    typer.echo(f"Updated tags for '{updated.id}': {', '.join(updated.tags)}")


@registry_app.command("archive")
def registry_archive_cmd(
    skill_id: str = typer.Argument(..., help="Registered skill ID."),
    unarchive: bool = typer.Option(False, "--unarchive", help="Restore an archived skill to active state."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Archive or unarchive a registered skill."""
    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    try:
        updated = reg.set_archived(skill_id, archived=not unarchive)
    except KeyError as exc:
        console.print(f"[red]Not Found:[/red] {exc}")
        raise typer.Exit(code=1)
    if json_output:
        typer.echo(updated.model_dump_json(indent=2))
        return
    state = "archived" if updated.archived else "active"
    typer.echo(f"Skill '{updated.id}' marked as {state}.")


@registry_app.command("export")
def registry_export_cmd(
    skill_id: str = typer.Argument(..., help="Registered skill ID to export."),
    dest_zip: Path = typer.Argument(..., help="Destination portable bundle zip path."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Allow overwriting an existing bundle zip."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Export a registered skill as a portable privacy-safe zip bundle."""
    resolved_dest = dest_zip.resolve()
    if resolved_dest.is_dir():
        console.print(f"[red]Invalid Destination:[/red] '{resolved_dest}' is a directory; pass a zip file path.")
        raise typer.Exit(code=2)
    if resolved_dest.exists() and not overwrite:
        console.print(
            f"[red]Export Blocked:[/red] Destination '{resolved_dest}' already exists. Pass --overwrite to replace."
        )
        raise typer.Exit(code=2)

    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    try:
        out = reg.export_skill_bundle(skill_id, resolved_dest)
    except KeyError as exc:
        console.print(f"[red]Not Found:[/red] {exc}")
        raise typer.Exit(code=1)
    except (PathSafetyError, ValueError) as exc:
        console.print(f"[red]Export Blocked:[/red] {exc}")
        raise typer.Exit(code=2)

    if json_output:
        typer.echo(json.dumps({"skill_id": skill_id, "bundle_path": str(out)}, indent=2))
        return
    typer.echo(str(out))


@registry_app.command("import")
def registry_import_cmd(
    bundle_zip: Path = typer.Argument(..., exists=True, dir_okay=False, help="Portable UASE skill bundle zip."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Replace an existing skill with the same ID."),
    allow_flagged: bool = typer.Option(False, "--allow-flagged", help="Override static security gate (not recommended)."),
    allow_hash_mismatch: bool = typer.Option(False, "--allow-hash-mismatch", help="Override declared tree_hash check."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Import a portable skill bundle through integrity, conflict, and Zero-Trust gates."""
    reg = SkillsRegistry(UasePaths.resolve(data_dir))
    try:
        stored = reg.import_skill_bundle(
            bundle_zip,
            allow_flagged=allow_flagged,
            overwrite=overwrite,
            allow_hash_mismatch=allow_hash_mismatch,
        )
    except (FileExistsError, RegistrySecurityError, PathSafetyError, ValueError) as exc:
        console.print(f"[red]Import Blocked:[/red] {exc}")
        raise typer.Exit(code=2)

    if json_output:
        typer.echo(stored.model_dump_json(indent=2))
        return
    typer.echo(f"Imported skill '{stored.id}' (version={stored.version}, security={stored.security_status}).")


@create_app.command("from-prompt")
def create_from_prompt_cmd(
    name: str = typer.Argument(..., help="Target skill name."),
    goal: str = typer.Option(..., "--goal", help="What this skill enables the agent to do."),
    output_dir: Path = typer.Option(Path("."), "--out", help="Parent directory where skill folder will be written."),
    trigger: Optional[list[str]] = typer.Option(None, "--trigger", help="Trigger phrase(s)."),
    license_id: str = typer.Option("MIT", "--license"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Create and validate a new Skill from a natural-language goal."""
    creator = SkillCreator()
    try:
        draft = creator.from_prompt(name=name, goal=goal, triggers=trigger, license_id=license_id)
        res = creator.export_skill(draft, output_dir)
    except (FileExistsError, FileNotFoundError, PathSafetyError, ValueError) as exc:
        console.print(f"[red]Create Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    if json_output:
        typer.echo(json.dumps({
            "output_dir": str(res.output_dir),
            "valid": res.valid,
            "consistency_errors": res.consistency_errors,
            "security": res.analysis.security.model_dump(),
        }, indent=2))
        return
    typer.echo(f"Created skill at {res.output_dir} (valid={res.valid})")


@create_app.command("from-repo")
def create_from_repo_cmd(
    repo_path: Path = typer.Argument(..., exists=True, file_okay=False, help="Local repository path."),
    output_dir: Path = typer.Option(Path("."), "--out", help="Parent directory for generated skill."),
    name: Optional[str] = typer.Option(None, "--name"),
) -> None:
    """Convert a local repository into a Skill without executing repository scripts."""
    creator = SkillCreator()
    try:
        draft = creator.from_repository(repo_path=repo_path, name=name)
        res = creator.export_skill(draft, output_dir)
    except (FileExistsError, FileNotFoundError, PathSafetyError, ValueError) as exc:
        console.print(f"[red]Create Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo(f"Created repository skill at {res.output_dir} (valid={res.valid})")


@create_app.command("from-docs")
def create_from_docs_cmd(
    name: str = typer.Argument(..., help="Target skill name."),
    goal: str = typer.Option(..., "--goal", help="What this skill enables the agent to do."),
    doc: list[Path] = typer.Option(..., "--doc", exists=True, dir_okay=False, help="Local documentation file path (repeatable)."),
    output_dir: Path = typer.Option(Path("."), "--out", help="Parent directory where skill folder will be written."),
    trigger: Optional[list[str]] = typer.Option(None, "--trigger", help="Trigger phrase(s)."),
    license_id: str = typer.Option("MIT", "--license"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Create a Skill from local technical documentation files."""
    creator = SkillCreator()
    try:
        draft = creator.from_documentation(
            doc_paths=doc,
            name=name,
            goal=goal,
            triggers=trigger,
            license_id=license_id,
        )
        res = creator.export_skill(draft, output_dir)
    except (FileExistsError, FileNotFoundError, PathSafetyError, ValueError) as exc:
        console.print(f"[red]Create Blocked:[/red] {exc}")
        raise typer.Exit(code=2)

    if json_output:
        typer.echo(json.dumps({
            "output_dir": str(res.output_dir),
            "valid": res.valid,
            "consistency_errors": res.consistency_errors,
            "security": res.analysis.security.model_dump(),
        }, indent=2))
        return
    typer.echo(f"Created docs skill at {res.output_dir} (valid={res.valid})")


@create_app.command("from-workflow")
def create_from_workflow_cmd(
    workflow_path: Path = typer.Argument(..., exists=True, dir_okay=False, help="Local YAML/JSON/Markdown workflow file."),
    output_dir: Path = typer.Option(Path("."), "--out", help="Parent directory where skill folder will be written."),
    name: Optional[str] = typer.Option(None, "--name", help="Optional target skill name override."),
    goal: Optional[str] = typer.Option(None, "--goal", help="Optional skill goal description."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Create a portable Skill from a local workflow file without executing workflow scripts."""
    creator = SkillCreator()
    try:
        draft = creator.from_workflow(workflow_path=workflow_path, name=name, goal=goal)
        res = creator.export_skill(draft, output_dir)
    except (FileExistsError, FileNotFoundError, PathSafetyError, ValueError) as exc:
        console.print(f"[red]Create Blocked:[/red] {exc}")
        raise typer.Exit(code=2)

    if json_output:
        typer.echo(json.dumps({
            "output_dir": str(res.output_dir),
            "valid": res.valid,
            "consistency_errors": res.consistency_errors,
            "security": res.analysis.security.model_dump(),
        }, indent=2))
        return
    typer.echo(f"Created workflow skill at {res.output_dir} (valid={res.valid})")


@edit_app.command("optimize")
def edit_optimize_cmd(
    skill_path: Path = typer.Argument(..., exists=True, file_okay=False),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Snapshot and optimize an existing skill's description and instructions."""
    try:
        editor = SkillEditor(UasePaths.resolve(data_dir))
        outcome = editor.optimize_skill(skill_path)
    except (FileNotFoundError, PathSafetyError, ValueError, RuntimeError) as exc:
        console.print(f"[red]Edit Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo(json.dumps({
        "target_dir": str(outcome.target_dir),
        "snapshot_dir": str(outcome.snapshot_dir),
        "changes": outcome.changes_applied,
        "modified_files": outcome.diff.modified_files if outcome.diff else [],
    }, indent=2))


@edit_app.command("rollback")
def edit_rollback_cmd(
    snapshot_dir: Path = typer.Argument(..., exists=True, file_okay=False),
    target_dir: Optional[Path] = typer.Option(None, "--target"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Rollback a skill directory to a saved snapshot."""
    try:
        editor = SkillEditor(UasePaths.resolve(data_dir))
        restored = editor.rollback(snapshot_dir, target_dir=target_dir)
    except (FileNotFoundError, PathSafetyError, ValueError, RuntimeError) as exc:
        console.print(f"[red]Rollback Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo(f"Rolled back cleanly to {restored}")


@edit_app.command("diff")
def edit_diff_cmd(
    before_dir: Path = typer.Argument(..., exists=True, file_okay=False, help="Baseline skill directory."),
    after_dir: Path = typer.Argument(..., exists=True, file_okay=False, help="Modified skill directory."),
    json_output: bool = typer.Option(False, "--json", help="Print structured JSON diff."),
) -> None:
    """Compare two Skill directories read-only without modifying files."""
    diff = diff_skills(before_dir, after_dir)
    if json_output:
        typer.echo(json.dumps({
            "before_hash": diff.before_hash,
            "after_hash": diff.after_hash,
            "added_files": diff.added_files,
            "removed_files": diff.removed_files,
            "modified_files": diff.modified_files,
            "unified_diffs": diff.unified_diffs,
        }, indent=2))
        return

    typer.echo(f"Before Hash: {diff.before_hash}")
    typer.echo(f"After Hash:  {diff.after_hash}")
    typer.echo(f"Added:       {diff.added_files}")
    typer.echo(f"Removed:     {diff.removed_files}")
    typer.echo(f"Modified:    {diff.modified_files}")
    for rel, patch in diff.unified_diffs.items():
        typer.echo(f"\n--- {rel} ---\n{patch}")


@test_app.command("run")
def test_run_cmd(
    skill_path: Path = typer.Argument(..., exists=True, file_okay=False, help="Path to skill directory."),
    runner_mode: str = typer.Option("static", "--runner", help="Runner mode: static | handoff | subprocess."),
    approve_exec: bool = typer.Option(False, "--approve-exec", help="Explicit approval required for subprocess runner."),
    dataset: Optional[Path] = typer.Option(None, "--dataset", help="Optional path to evals.json."),
    handoff_dir: Optional[Path] = typer.Option(None, "--handoff-dir", help="Workspace dir for handoff runner."),
    html_out: Optional[Path] = typer.Option(None, "--html-out", help="Write static HTML review file."),
    json_output: bool = typer.Option(False, "--json", help="Print structured JSON report."),
) -> None:
    """Run 4-tier evaluation (L1-L4) on a Skill without executing untrusted scripts by default."""
    svc = TestingService()
    mode = runner_mode.strip().lower()
    if mode == "static":
        runner = StaticRunner()
    elif mode == "handoff":
        ws = handoff_dir or (UasePaths.resolve().cache_dir / "handoff" / skill_path.name)
        runner = HandoffRunner(ws)
    elif mode == "subprocess":
        if not approve_exec:
            console.print(
                "[red]Execution Blocked:[/red] SubprocessRunner is disabled by default; "
                "pass --approve-exec explicitly for trusted local skills."
            )
            raise typer.Exit(code=2)
        runner = SubprocessRunner(explicit_approval=approve_exec)
    else:
        console.print(f"[red]Unsupported runner mode:[/red] {runner_mode}")
        raise typer.Exit(code=2)

    try:
        report = svc.evaluate_all(skill_path, dataset_path=dataset, runner=runner)
    except SubprocessSecurityError as exc:
        console.print(f"[red]Execution Blocked:[/red] {exc}")
        raise typer.Exit(code=2)

    if html_out is not None:
        write_static_eval_html(report, html_out)

    if json_output:
        typer.echo(report.model_dump_json(indent=2))
        return

    console.print(f"[bold]Skill:[/bold] {report.skill_name} | [bold]Status:[/bold] {report.status.value}")
    console.print(f"[bold]L1 Structural:[/bold] passed={report.l1_structural.passed} ({len(report.l1_structural.findings)} finding(s))")
    if report.l2_quality:
        console.print(
            f"[bold]L2 Quality/Security:[/bold] passed={report.l2_quality.passed} "
            f"(contradictions={len(report.l2_quality.contradictions)}, security={report.l2_quality.security_passed})"
        )
    if report.l3_functional:
        console.print(
            f"[bold]L3 Functional:[/bold] executed_any={report.l3_functional.executed_any}, "
            f"passed={report.l3_functional.passed}, pass_rate={report.l3_functional.pass_rate}"
        )
    if html_out is not None:
        console.print(f"[green]Static HTML review written to:[/green] {html_out.resolve()}")


@compat_app.command("matrix")
def compat_matrix_cmd(
    target_path: Optional[Path] = typer.Argument(None, help="Optional local skill/resource path to evaluate."),
    kind: Optional[ResourceKind] = typer.Option(None, "--kind", help="Optional explicit ResourceKind."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Show documented platform specs or evaluate a skill across all platforms."""
    engine = CompatibilityEngine()
    if target_path is None:
        specs = engine.list_platforms()
        if json_output:
            typer.echo(json.dumps([s.model_dump() for s in specs], indent=2))
            return
        table = Table(title="UASE Platform Compatibility Matrix (Documented Specs)")
        table.add_column("Platform", style="cyan")
        table.add_column("Project Path")
        table.add_column("Global Path")
        table.add_column("Formats")
        for s in specs:
            table.add_row(s.platform_id, s.project_skills_dir or "N/A", s.global_skills_dir or "N/A", ", ".join(s.supported_formats))
        console.print(table)
        return

    matrix = engine.build_matrix(target_path, resource_kind=kind)
    if json_output:
        typer.echo(matrix.model_dump_json(indent=2))
        return
    table = Table(title=f"Compatibility Matrix for '{matrix.resource_name}'")
    table.add_column("Platform", style="cyan")
    table.add_column("Level", style="magenta")
    table.add_column("Conversion")
    table.add_column("Notes")
    for pid, assess in matrix.assessments.items():
        table.add_row(pid, assess.level.value, str(assess.conversion_required), "; ".join(assess.reasons[:2]))
    console.print(table)


@compat_app.command("check")
def compat_check_cmd(
    target_path: Path = typer.Argument(..., exists=True),
    platform: str = typer.Option(..., "--platform", help="Target platform ID."),
    kind: Optional[ResourceKind] = typer.Option(None, "--kind"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Check compatibility of a local skill or resource for one target platform."""
    engine = CompatibilityEngine()
    assess = engine.assess(target_path, platform, resource_kind=kind)
    if json_output:
        typer.echo(assess.model_dump_json(indent=2))
        return
    console.print(f"[bold]{assess.display_name}:[/bold] {assess.level.value} (conversion={assess.conversion_required})")
    for r in assess.reasons:
        console.print(f"  - {r}")


@install_app.command("preview")
def install_preview_cmd(
    source_path: Path = typer.Argument(..., exists=True),
    platform: str = typer.Option(..., "--platform"),
    scope: str = typer.Option("project", "--scope"),
    workspace: Optional[Path] = typer.Option(None, "--workspace"),
    output_dir: Optional[Path] = typer.Option(None, "--out"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Preview installation changes (dry-run only; makes no filesystem changes)."""
    installer = SafeInstaller(UasePaths.resolve(data_dir))
    try:
        res = installer.install(
            source_path,
            platform_id=platform,
            scope=scope,
            workspace=workspace,
            output_dir=output_dir,
            dry_run=True,
            allow_global=(scope == "global"),
        )
    except InstallSecurityError as exc:
        console.print(f"[red]Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    if json_output:
        typer.echo(res.model_dump_json(indent=2))
        return
    console.print(f"[bold]Dry-Run Preview:[/bold] {res.target_path} ({res.compatibility_level.value})")
    if res.preview:
        console.print(f"  Create: {res.preview.files_to_create}")
        console.print(f"  Replace: {res.preview.files_to_replace}")


@install_app.command("apply")
def install_apply_cmd(
    source_path: Path = typer.Argument(..., exists=True),
    platform: str = typer.Option(..., "--platform"),
    scope: str = typer.Option("project", "--scope"),
    workspace: Optional[Path] = typer.Option(None, "--workspace"),
    output_dir: Optional[Path] = typer.Option(None, "--out"),
    dry_run: bool = typer.Option(True, "--dry-run/--apply", help="Defaults to dry-run; pass --apply to write files."),
    allow_global: bool = typer.Option(False, "--allow-global", help="Required for global scope."),
    allow_overwrite: bool = typer.Option(False, "--allow-overwrite", help="Allow overwriting existing skill."),
    conflict: str = typer.Option("abort", "--conflict", help="abort | backup_and_replace | rename"),
    mode: str = typer.Option("copy", "--mode", help="copy | symlink"),
    allow_conversion: bool = typer.Option(False, "--allow-conversion", help="Approve scope-changing rule/instruction conversion."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Safely install or package a Skill with mandatory backup and verification."""
    installer = SafeInstaller(UasePaths.resolve(data_dir))
    try:
        res = installer.install(
            source_path,
            platform_id=platform,
            scope=scope,
            workspace=workspace,
            output_dir=output_dir,
            dry_run=dry_run,
            allow_global=allow_global,
            allow_overwrite=allow_overwrite,
            conflict_policy=conflict,
            mode=mode,
            allow_scope_changing_conversion=allow_conversion,
        )
    except InstallSecurityError as exc:
        console.print(f"[red]Install Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo(res.model_dump_json(indent=2))


@install_app.command("verify")
def install_verify_cmd(
    target_path: Path = typer.Argument(..., exists=True),
    platform: str = typer.Option(..., "--platform"),
) -> None:
    """Verify an installed skill directory or .skill package."""
    from uase.adapters.platforms import get_platform_adapter

    adapter = get_platform_adapter(platform)
    ver = adapter.verify_installation(target_path)
    typer.echo(ver.model_dump_json(indent=2))
    if not ver.verified:
        raise typer.Exit(code=1)


@install_app.command("rollback")
def install_rollback_cmd(
    backup_dir: Path = typer.Argument(..., exists=True, file_okay=False),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Rollback an installation using its backup snapshot."""
    installer = SafeInstaller(UasePaths.resolve(data_dir))
    res = installer.rollback(backup_dir)
    typer.echo(res.model_dump_json(indent=2))


@install_app.command("uninstall")
def install_uninstall_cmd(
    target_dir: Path = typer.Argument(..., exists=True),
    platform: str = typer.Option(..., "--platform"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Safely uninstall only UASE-managed files from target_dir."""
    installer = SafeInstaller(UasePaths.resolve(data_dir))
    try:
        res = installer.uninstall(target_dir, platform_id=platform)
    except InstallSecurityError as exc:
        console.print(f"[red]Uninstall Blocked:[/red] {exc}")
        raise typer.Exit(code=2)
    typer.echo(res.model_dump_json(indent=2))


@update_app.command("check")
def update_check_cmd(
    skill_id: Optional[str] = typer.Argument(None, help="Registry skill ID (omit to check all active)."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    no_etag: bool = typer.Option(False, "--no-etag"),
) -> None:
    """Check registered skill(s) for upstream updates without modifying installed files."""
    checker = UpdateChecker(paths=UasePaths.resolve(data_dir))
    reports = [checker.check_skill(skill_id, use_etag=not no_etag)] if skill_id else checker.check_all(use_etag=not no_etag)
    typer.echo(json.dumps([r.model_dump() for r in reports], indent=2))


@update_app.command("report")
def update_report_cmd(
    skill_id: str = typer.Argument(..., help="Registry skill ID."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Show the latest recorded update report for a skill."""
    store = UpdateHistoryStore(UasePaths.resolve(data_dir))
    hist = store.list_history(skill_id=skill_id, limit=1)
    if not hist:
        console.print(f"No update check history recorded for '{skill_id}'.")
        raise typer.Exit(code=1)
    typer.echo(hist[0].model_dump_json(indent=2))


@update_app.command("history")
def update_history_cmd(
    skill_id: Optional[str] = typer.Argument(None),
    limit: int = typer.Option(20, "--limit"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
) -> None:
    """Show recorded update check history."""
    store = UpdateHistoryStore(UasePaths.resolve(data_dir))
    hist = store.list_history(skill_id=skill_id, limit=limit)
    typer.echo(json.dumps([r.model_dump() for r in hist], indent=2))
