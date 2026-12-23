"""Module 8 (D3.4) — Non-destructive Skills Update Monitor with ETag & change detection."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol, runtime_checkable
from urllib.parse import unquote, urlparse

import httpx
from pydantic import BaseModel, Field

from uase.core.config import UasePaths
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.hashing import collect_skill_text_files, compute_tree_hash_v2, sha256_bytes
from uase.core.models import RegistryEntry, utc_now_iso
from uase.core.storage import recover_interrupted_restore, sqlite_connect, storage_operation_lock
from uase.modules.analyzer import _detect_external_dependencies
from uase.modules.registry import SkillsRegistry
from uase.security.license_check import inspect_skill_license
from uase.security.scanner import SEVERITY_RANK, scan_skill_directory, scan_text


class SourceStateSnapshot(BaseModel):
    """Metadata and file hashes fetched read-only from an upstream skill source."""

    source_adapter: str
    source_url: str
    not_modified: bool = False
    etag: str | None = None
    detected_version: str | None = None
    tree_hash_v2: str | None = None
    file_hashes: dict[str, str] = Field(default_factory=dict)
    license: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    skill_md_content: str | None = None
    archived: bool = False
    stale: bool = False
    pushed_at: str | None = None
    security_risk_level: str = "unscanned"
    security_findings_count: int = 0
    unverified_fields: list[str] = Field(default_factory=list)


class UpdateReport(BaseModel):
    """Structured non-destructive update analysis report for a registered Skill."""

    skill_id: str
    current_version: str
    detected_version: str | None = None
    source_url: str
    etag: str | None = None
    not_modified: bool = False
    update_available: bool = False
    files_changed: dict[str, list[str]] = Field(
        default_factory=lambda: {"added": [], "removed": [], "modified": []}
    )
    license_changed: bool = False
    old_license: str | None = None
    new_license: str | None = None
    dependencies_changed: dict[str, list[str]] = Field(
        default_factory=lambda: {"added": [], "removed": []}
    )
    structure_changed: bool = False
    repo_archived: bool = False
    repo_stale: bool = False
    security_risk_level: str = "unscanned"
    security_findings_count: int = 0
    compatibility_after_update: str = "unchanged_or_unverified"
    recommendation: str = "up_to_date"
    unverified_fields: list[str] = Field(default_factory=list)
    error: str | None = None
    checked_at: str = Field(default_factory=utc_now_iso)


@runtime_checkable
class UpdateSourceAdapter(Protocol):
    """Protocol for checking upstream skill updates without auto-installing or running code."""

    adapter_id: str

    def can_handle(self, entry: RegistryEntry) -> bool:
        """Return True if this adapter can inspect entry's upstream source."""
        ...

    def fetch_state(self, entry: RegistryEntry, etag: str | None = None) -> SourceStateSnapshot:
        """Fetch upstream metadata/checksums (supporting conditional ETag requests)."""
        ...


class VersionComparator:
    """Compares version strings, commit SHAs, and tree hashes."""

    SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")

    @classmethod
    def parse_semver(cls, value: str | None) -> tuple[int, int, int] | None:
        if not value:
            return None
        m = cls.SEMVER_RE.match(value.strip())
        if not m:
            return None
        return int(m.group(1)), int(m.group(2)), int(m.group(3))

    @classmethod
    def is_newer(cls, current: str | None, candidate: str | None) -> bool:
        if not candidate:
            return False
        cur_sv = cls.parse_semver(current)
        cand_sv = cls.parse_semver(candidate)
        if cur_sv is not None and cand_sv is not None:
            return cand_sv > cur_sv
        if current and candidate:
            return candidate.strip() != current.strip()
        return True


def _is_stale_iso(iso_ts: str | None) -> bool:
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
    except ValueError:
        return False
    return datetime.now(timezone.utc) - dt > timedelta(days=365)


def _local_path_from_entry(entry: RegistryEntry) -> Path | None:
    if entry.source_url and entry.source_url.startswith("file://"):
        parsed = urlparse(entry.source_url)
        raw_path = unquote(parsed.path)
        if os.name == "nt" and raw_path.startswith("/") and len(raw_path) > 2 and raw_path[2] == ":":
            raw_path = raw_path[1:]
        return Path(raw_path)
    if entry.source_url and Path(entry.source_url).exists():
        return Path(entry.source_url)
    if entry.source and Path(entry.source).exists():
        return Path(entry.source)
    return None


class LocalPathUpdateAdapter:
    """Checks local filesystem origin directories for changes without executing scripts."""

    adapter_id = "local_path"

    def can_handle(self, entry: RegistryEntry) -> bool:
        p = _local_path_from_entry(entry)
        return p is not None and p.is_dir()

    def fetch_state(self, entry: RegistryEntry, etag: str | None = None) -> SourceStateSnapshot:
        origin = _local_path_from_entry(entry)
        if origin is None or not origin.is_dir():
            raise FileNotFoundError(f"Local origin directory not found for '{entry.id}'.")

        tree_hash = compute_tree_hash_v2(origin)
        if etag and etag == tree_hash:
            return SourceStateSnapshot(
                source_adapter=self.adapter_id,
                source_url=str(origin),
                not_modified=True,
                etag=tree_hash,
                tree_hash_v2=tree_hash,
            )

        file_hashes = {
            rel: sha256_bytes(content) for rel, content in collect_skill_text_files(origin)
        }
        skill_md_path = origin / "SKILL.md"
        skill_md_text = (
            skill_md_path.read_text(encoding="utf-8", errors="replace")
            if skill_md_path.is_file()
            else ""
        )
        fm = parse_and_validate_frontmatter(skill_md_text) if skill_md_text else None
        meta_ver = (
            str(fm.data.get("metadata", {}).get("version"))
            if fm and isinstance(fm.data.get("metadata"), dict) and fm.data["metadata"].get("version")
            else None
        )
        fm_lic = fm.data.get("license") if fm and isinstance(fm.data.get("license"), str) else None
        lic_info = inspect_skill_license(origin, frontmatter_license=fm_lic)
        deps = _detect_external_dependencies(origin, fm.body if fm else "")
        sec = scan_skill_directory(origin)

        return SourceStateSnapshot(
            source_adapter=self.adapter_id,
            source_url=str(origin),
            not_modified=False,
            etag=tree_hash,
            detected_version=meta_ver,
            tree_hash_v2=tree_hash,
            file_hashes=file_hashes,
            license=lic_info.spdx_id or lic_info.parent_repo_license,
            dependencies=deps,
            skill_md_content=skill_md_text or None,
            security_risk_level=sec.risk_level,
            security_findings_count=len(sec.findings),
            unverified_fields=[] if meta_ver else ["detected_version"],
        )


class GitHubUpdateAdapter:
    """Checks GitHub repositories via REST API using ETag conditional requests."""

    adapter_id = "github_update"

    def __init__(
        self,
        api_base: str = "https://api.github.com",
        raw_base: str = "https://raw.githubusercontent.com",
        client: httpx.Client | None = None,
        token: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.raw_base = raw_base.rstrip("/")
        self._client = client
        self.token = token or os.environ.get("GITHUB_TOKEN")
        self.timeout = timeout

    @staticmethod
    def _extract_owner_repo(entry: RegistryEntry) -> str | None:
        for candidate in (entry.source_url or "", entry.source or ""):
            m = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", candidate)
            if m:
                return m.group(1).removesuffix(".git")
        if entry.source and "/" in entry.source and "://" not in entry.source and not Path(entry.source).exists():
            return entry.source.strip("/")
        return None

    def can_handle(self, entry: RegistryEntry) -> bool:
        return self._extract_owner_repo(entry) is not None

    def _get(self, url: str, headers: dict[str, str]) -> httpx.Response:
        for attempt in range(2):
            if self._client is not None:
                resp = self._client.get(url, headers=headers, timeout=self.timeout)
            else:
                resp = httpx.get(url, headers=headers, timeout=self.timeout)
            if resp.status_code == 429 and attempt == 0:
                try:
                    retry_after = min(max(float(resp.headers.get("Retry-After", "1")), 0.0), 3.0)
                except ValueError:
                    retry_after = 1.0
                time.sleep(retry_after)
                continue
            return resp
        return resp

    def fetch_state(self, entry: RegistryEntry, etag: str | None = None) -> SourceStateSnapshot:
        owner_repo = self._extract_owner_repo(entry)
        if not owner_repo:
            raise ValueError(f"Cannot resolve GitHub owner/repo for '{entry.id}'.")

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "uase-update-monitor/0.1",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if etag:
            headers["If-None-Match"] = etag

        repo_url = f"{self.api_base}/repos/{owner_repo}"
        resp = self._get(repo_url, headers)
        if resp.status_code == 304:
            return SourceStateSnapshot(
                source_adapter=self.adapter_id,
                source_url=f"https://github.com/{owner_repo}",
                not_modified=True,
                etag=etag,
            )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"Malformed GitHub repository response for '{owner_repo}'.")
        new_etag = resp.headers.get("ETag")
        branch = str(data.get("default_branch") or "main")
        lic_obj = data.get("license") or {}
        spdx = lic_obj.get("spdx_id") if isinstance(lic_obj, dict) else None
        if spdx == "NOASSERTION":
            spdx = None

        archived = bool(data.get("archived"))
        pushed_at = data.get("pushed_at")
        stale = _is_stale_iso(pushed_at)

        # Fetch commit head SHA read-only
        head_sha: str | None = None
        commit_resp = self._get(f"{self.api_base}/repos/{owner_repo}/commits/{branch}", headers)
        if commit_resp.status_code == 200:
            head_sha = str(commit_resp.json().get("sha") or "")[:12] or None

        # Optionally fetch root SKILL.md read-only to check frontmatter & static security
        skill_md_content: str | None = None
        file_hashes: dict[str, str] = {}
        sec_risk = "unscanned"
        sec_count = 0
        raw_resp = self._get(f"{self.raw_base}/{owner_repo}/{branch}/SKILL.md", {"User-Agent": "uase-update-monitor/0.1"})
        if raw_resp.status_code == 200:
            skill_md_content = raw_resp.text
            file_hashes["SKILL.md"] = sha256_bytes(raw_resp.content)
            findings = scan_text(skill_md_content, "SKILL.md")
            sec_count = len(findings)
            if sec_count == 0:
                sec_risk = "no_static_findings"
            else:
                highest = max(findings, key=lambda f: SEVERITY_RANK.get(f.severity, 0))
                sec_risk = highest.severity.value

        unverified = ["full_repo_tree_hash", "dependencies"]
        if skill_md_content is None:
            unverified.append("skill_md_content")

        return SourceStateSnapshot(
            source_adapter=self.adapter_id,
            source_url=str(data.get("html_url") or f"https://github.com/{owner_repo}"),
            not_modified=False,
            etag=new_etag,
            detected_version=head_sha or pushed_at,
            file_hashes=file_hashes,
            license=spdx,
            skill_md_content=skill_md_content,
            archived=archived,
            stale=stale,
            pushed_at=pushed_at,
            security_risk_level=sec_risk,
            security_findings_count=sec_count,
            unverified_fields=unverified,
        )


class GitLabUpdateAdapter:
    """Checks GitLab repositories via REST API v4 with ETag conditional support."""

    adapter_id = "gitlab_update"

    def __init__(
        self,
        base_url: str = "https://gitlab.com",
        client: httpx.Client | None = None,
        token: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client
        self.token = token or os.environ.get("GITLAB_TOKEN")
        self.timeout = timeout

    @staticmethod
    def _extract_project_path(entry: RegistryEntry) -> str | None:
        for candidate in (entry.source_url or "", entry.source or ""):
            m = re.search(r"gitlab\.com/([A-Za-z0-9_./-]+?)(?:\.git)?/?$", candidate)
            if m:
                return m.group(1)
        return None

    def can_handle(self, entry: RegistryEntry) -> bool:
        return self._extract_project_path(entry) is not None

    def fetch_state(self, entry: RegistryEntry, etag: str | None = None) -> SourceStateSnapshot:
        project_path = self._extract_project_path(entry)
        if not project_path:
            raise ValueError(f"Cannot resolve GitLab project path for '{entry.id}'.")

        encoded = project_path.replace("/", "%2F")
        url = f"{self.base_url}/api/v4/projects/{encoded}"
        headers = {"User-Agent": "uase-update-monitor/0.1"}
        if self.token:
            headers["PRIVATE-TOKEN"] = self.token
        if etag:
            headers["If-None-Match"] = etag

        for attempt in range(2):
            if self._client is not None:
                resp = self._client.get(url, headers=headers, timeout=self.timeout)
            else:
                resp = httpx.get(url, headers=headers, timeout=self.timeout)
            if resp.status_code == 429 and attempt == 0:
                time.sleep(min(float(resp.headers.get("Retry-After", "1")), 3.0))
                continue
            if resp.status_code == 304:
                return SourceStateSnapshot(
                    source_adapter=self.adapter_id,
                    source_url=f"{self.base_url}/{project_path}",
                    not_modified=True,
                    etag=etag,
                )
            resp.raise_for_status()
            data = resp.json()
            lic = data.get("license")
            spdx = lic.get("key") if isinstance(lic, dict) else None
            last_act = data.get("last_activity_at")
            return SourceStateSnapshot(
                source_adapter=self.adapter_id,
                source_url=str(data.get("web_url") or f"{self.base_url}/{project_path}"),
                not_modified=False,
                etag=resp.headers.get("ETag"),
                detected_version=last_act,
                license=spdx,
                archived=bool(data.get("archived")),
                stale=_is_stale_iso(last_act),
                pushed_at=last_act,
                unverified_fields=["full_repo_tree_hash", "dependencies", "skill_md_content"],
            )
        raise RuntimeError("GitLab rate limit retries exhausted.")


class ChangeDetector:
    """Compares stored RegistryEntry state against fetched upstream SourceStateSnapshot."""

    @staticmethod
    def _local_file_hashes(entry: RegistryEntry) -> dict[str, str]:
        if not entry.storage_path:
            return {}
        stored_dir = Path(entry.storage_path)
        if not stored_dir.is_dir():
            return {}
        return {rel: sha256_bytes(data) for rel, data in collect_skill_text_files(stored_dir)}

    @staticmethod
    def _local_dependencies(entry: RegistryEntry) -> list[str]:
        if not entry.storage_path:
            return []
        stored_dir = Path(entry.storage_path)
        if not stored_dir.is_dir():
            return []
        skill_md = stored_dir / "SKILL.md"
        body = skill_md.read_text(encoding="utf-8", errors="replace") if skill_md.is_file() else ""
        return _detect_external_dependencies(stored_dir, body)

    def detect(self, entry: RegistryEntry, snapshot: SourceStateSnapshot) -> UpdateReport:
        """Analyze differences and return a non-destructive recommendation."""
        if snapshot.not_modified:
            return UpdateReport(
                skill_id=entry.id,
                current_version=entry.version,
                detected_version=entry.version,
                source_url=snapshot.source_url,
                etag=snapshot.etag,
                not_modified=True,
                update_available=False,
                old_license=entry.license,
                new_license=entry.license,
                security_risk_level=entry.security_status,
                recommendation="up_to_date",
                unverified_fields=snapshot.unverified_fields,
            )

        local_hashes = self._local_file_hashes(entry)
        added: list[str] = []
        removed: list[str] = []
        modified: list[str] = []
        if snapshot.file_hashes and local_hashes:
            added = sorted(set(snapshot.file_hashes) - set(local_hashes))
            if snapshot.source_adapter == "local_path":
                removed = sorted(set(local_hashes) - set(snapshot.file_hashes))
            modified = sorted(
                k for k in (set(snapshot.file_hashes) & set(local_hashes))
                if snapshot.file_hashes[k] != local_hashes[k]
            )

        tree_changed = bool(
            snapshot.tree_hash_v2 and entry.tree_hash and snapshot.tree_hash_v2 != entry.tree_hash
        )
        ver_newer = VersionComparator.is_newer(entry.version, snapshot.detected_version)
        content_changed = tree_changed or bool(added or removed or modified)

        old_lic = entry.license
        new_lic = snapshot.license
        license_changed = bool(new_lic and old_lic and new_lic.lower() != old_lic.lower()) or bool(
            new_lic and not old_lic
        )

        local_deps = set(self._local_dependencies(entry))
        new_deps = set(snapshot.dependencies)
        deps_inspected = "dependencies" not in snapshot.unverified_fields
        deps_added = sorted(new_deps - local_deps) if (deps_inspected or snapshot.dependencies) else []
        deps_removed = sorted(local_deps - new_deps) if (deps_inspected or snapshot.dependencies) else []

        structure_changed = False
        compat_note = "unchanged_or_unverified"
        if snapshot.skill_md_content:
            fm = parse_and_validate_frontmatter(snapshot.skill_md_content)
            if not fm.valid:
                structure_changed = True
                compat_note = f"breaking_invalid_frontmatter: {'; '.join(fm.errors)}"
            elif fm.data.get("allowed-tools"):
                compat_note = "note_uses_allowed_tools_may_be_partial_on_non_claude"
            else:
                compat_note = "agentskills_compatible"
        elif "SKILL.md" in removed:
            structure_changed = True
            compat_note = "breaking_missing_skill_md"
        if "SKILL.md" in modified:
            structure_changed = True

        update_available = content_changed or ver_newer or license_changed

        if snapshot.security_risk_level in {"medium", "high", "critical"}:
            rec = "block_security_risk"
        elif snapshot.archived or snapshot.stale:
            rec = "warning_archived_or_stale"
        elif license_changed or structure_changed or deps_added:
            rec = "manual_review_breaking_or_license"
        elif update_available:
            rec = "review_and_update"
        else:
            rec = "up_to_date"

        return UpdateReport(
            skill_id=entry.id,
            current_version=entry.version,
            detected_version=snapshot.detected_version,
            source_url=snapshot.source_url,
            etag=snapshot.etag,
            not_modified=False,
            update_available=update_available,
            files_changed={"added": added, "removed": removed, "modified": modified},
            license_changed=license_changed,
            old_license=old_lic,
            new_license=new_lic,
            dependencies_changed={"added": deps_added, "removed": deps_removed},
            structure_changed=structure_changed,
            repo_archived=snapshot.archived,
            repo_stale=snapshot.stale,
            security_risk_level=snapshot.security_risk_level,
            security_findings_count=snapshot.security_findings_count,
            compatibility_after_update=compat_note,
            recommendation=rec,
            unverified_fields=snapshot.unverified_fields,
        )


class UpdateHistoryStore:
    """SQLite store for ETag cache and historical UpdateReports (never modifies skill files)."""

    def __init__(self, paths: UasePaths | None = None) -> None:
        self.paths = paths or UasePaths.resolve()
        self.paths.ensure_dirs()
        self.db_path = self.paths.data_dir / "updates.db"
        recover_interrupted_restore(
            data_dir=self.paths.data_dir,
            backups_dir=self.paths.backups_dir,
            db_path=self.paths.db_path,
            skills_dir=self.paths.skills_dir,
        )
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with sqlite_connect(self.db_path, timeout=30.0) as conn:
            yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS update_etags (
                    skill_id TEXT PRIMARY KEY,
                    etag TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS update_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    skill_id TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    update_available INTEGER NOT NULL,
                    recommendation TEXT NOT NULL,
                    report_json TEXT NOT NULL
                )
                """
            )

    def get_etag(self, skill_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT etag FROM update_etags WHERE skill_id = ?", (skill_id,)).fetchone()
        return row["etag"] if row else None

    def save_report(self, report: UpdateReport) -> None:
        with storage_operation_lock(self.paths.data_dir):
            recover_interrupted_restore(
                data_dir=self.paths.data_dir,
                backups_dir=self.paths.backups_dir,
                db_path=self.paths.db_path,
                skills_dir=self.paths.skills_dir,
            )
            with self._connect() as conn:
                if report.etag:
                    conn.execute(
                        """
                        INSERT INTO update_etags (skill_id, etag, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(skill_id) DO UPDATE SET etag=excluded.etag, updated_at=excluded.updated_at
                        """,
                        (report.skill_id, report.etag, report.checked_at),
                    )
                conn.execute(
                    """
                    INSERT INTO update_history (skill_id, checked_at, update_available, recommendation, report_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        report.skill_id,
                        report.checked_at,
                        int(report.update_available),
                        report.recommendation,
                        report.model_dump_json(),
                    ),
                )

    def list_history(self, skill_id: str | None = None, limit: int = 20) -> list[UpdateReport]:
        sql = "SELECT report_json FROM update_history"
        params: list[Any] = []
        if skill_id:
            sql += " WHERE skill_id = ?"
            params.append(skill_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [UpdateReport.model_validate_json(r["report_json"]) for r in rows]


class UpdateChecker:
    """Orchestrates non-destructive update checks across registered skills."""

    def __init__(
        self,
        registry: SkillsRegistry | None = None,
        history: UpdateHistoryStore | None = None,
        adapters: list[UpdateSourceAdapter] | None = None,
        paths: UasePaths | None = None,
    ) -> None:
        resolved_paths = paths or (registry.paths if registry else UasePaths.resolve())
        self.registry = registry or SkillsRegistry(resolved_paths)
        self.history = history or UpdateHistoryStore(resolved_paths)
        self.adapters: list[UpdateSourceAdapter] = adapters or [
            LocalPathUpdateAdapter(),
            GitHubUpdateAdapter(),
            GitLabUpdateAdapter(),
        ]
        self.detector = ChangeDetector()

    def check_skill(self, skill_id: str, use_etag: bool = True) -> UpdateReport:
        """Check upstream source for a single registered skill without mutating active files."""
        entry = self.registry.get(skill_id)
        if entry is None:
            raise KeyError(f"Skill '{skill_id}' not found in registry.")

        adapter = next((a for a in self.adapters if a.can_handle(entry)), None)
        if adapter is None:
            report = UpdateReport(
                skill_id=entry.id,
                current_version=entry.version,
                source_url=entry.source_url or entry.source,
                recommendation="check_failed",
                error=f"No UpdateSourceAdapter available for source '{entry.source_url or entry.source}'.",
                unverified_fields=["all_upstream_fields"],
            )
            self.history.save_report(report)
            return report

        etag = self.history.get_etag(entry.id) if use_etag else None
        try:
            snapshot = adapter.fetch_state(entry, etag=etag)
            report = self.detector.detect(entry, snapshot)
        except Exception as exc:  # noqa: BLE001
            report = UpdateReport(
                skill_id=entry.id,
                current_version=entry.version,
                source_url=entry.source_url or entry.source,
                old_license=entry.license,
                recommendation="check_failed",
                error=str(exc),
                unverified_fields=["all_upstream_fields"],
            )

        self.history.save_report(report)
        return report

    def check_all(self, use_etag: bool = True) -> list[UpdateReport]:
        """Check all active (non-archived) skills in the Registry."""
        entries = self.registry.search(query="", include_archived=False)
        return [self.check_skill(e.id, use_etag=use_etag) for e in entries]
