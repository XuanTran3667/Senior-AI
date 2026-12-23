# Known Limitations & Verification Boundaries

This document separates verified behavior from mocked, unverified, and deferred areas.

## Verification Classification Matrix

| Capability / Area | Status | Notes |
|---|---|---|
| Core parsing, hashing, static scanner, path guards, license checks | **Verified current capability** | Real implementations tested in `tests/unit/` and `tests/integration/`. |
| Local FS discovery, Creator (offline template), Editor, SQLite FTS5 Registry, v2 Backup/Restore & Crash Recovery | **Verified current capability** | Real SQLite, filesystem, zip, and multi-process `subprocess` crash tests on Windows. |
| Compatibility Matrix, SafeInstaller (`copy` mode), `install verify`, rollback, uninstall, revalidation | **Verified current capability** | Real temporary workspace directories across Antigravity and partner platforms. |
| CLI (`uase` & Typer `CliRunner`) + Meta-Skill command consistency | **Verified current capability** | Verified across all 9 command groups and `uase.exe`. |
| Discovery adapters (`skills_sh`, `github`, `huggingface`, `gitlab`, `mcp_registry`, `awesome_web`, `well_known`) & Update Monitor (`GitHubUpdateAdapter`, `GitLabUpdateAdapter`) | **Tested with mocks or fixtures** | Verified via `httpx.MockTransport` and local Markdown fixtures; live external endpoints not called. |
| `ModelEndpointGenerationProvider` HTTP calls | **Tested with mocks or fixtures** | Verified fallback and redaction via `httpx.MockTransport`; live LLM endpoints not called. |
| Live external APIs (GitHub/GitLab/HF/MCP Registry/skills.sh/LLM endpoints) | **Not tested** | Unauthorized in offline/CI test runs; live schema drift or rate limits outside mock fixtures remain unverified. |
| Hosted GitHub Actions CI (Ubuntu and Windows; Python 3.12 and 3.13) | **Verified on the public preview commit** | All four jobs passed in [run 51353745312](https://github.com/XuanTran3667/Senior-AI/actions/runs/51353745312) at `00070d6`. This validates the offline test suite, not live external APIs or Antigravity App UI. |
| Antigravity App UI visibility, `/uase-manager` slash command, autonomous Meta-Skill triggering | **Not tested** | Cannot be verified from pytest/CLI alone; requires manual inspection in a fresh Antigravity App conversation. |
| Windows `mode="symlink"` successful target swap | **Not tested live without privilege** | `verify_symlink_support()` returns `False` on unprivileged Windows without Developer Mode; symlink failure rollback was tested via monkeypatch. |
| Multi-workspace / Global Skill management & live remote Skill auto-sync | **Deferred** | Out of scope by locked architectural decision (`uase-manager` remains Workspace-only). |

## Specific Technical & Operational Limitations

1. **Static Security Scan Scope:** `scan_skill_directory()` inspects text files via static regex rules (`static_analysis_only`). It does not execute code or inspect binary payloads, and cannot guarantee runtime safety.
2. **`SubprocessRunner` Is Not a Sandbox:** `SubprocessRunner` strips sensitive environment variables and enforces timeouts/output caps, but is **not** an OS/container security sandbox.
3. **LLM Judge Advisory Only:** `LlmJudgeAdapter` grades cannot override deterministic assertion failures or elevate static runs to `verified_functional`.
4. **Heuristic Discovery Ranking:** `DiscoveryService` weights (`0.55` adoption, `0.45` endorsement, `0.5` neutral fallback) are deterministic heuristics rather than empirically calibrated relevance models.
5. **Cross-Source Deduplication:** `DiscoveryService` deduplicates strictly by `candidate.id`. Identical projects surfaced under different adapter IDs (e.g., `github:owner/repo` vs `skills_sh:owner/repo/skill`) appear as separate candidates.
6. **Unknown Platform Metadata:** Sources that do not publish platform compatibility remain labeled `unknown` and are excluded when `--platform` is set unless `--include-unknown-platform` is passed.
7. **Cooperative Storage Locking:** `storage_operation_lock` protects concurrent UASE processes (`registry.py`, `installer.py`, `editor.py`, `monitor.py`). External tools editing `registry.db`, `updates.db`, or `installs.json` without UASE's lock contract are not coordinated.
8. **Update History Retention:** `updates.db` appends every `UpdateReport` without automatic pruning or retention compaction; long-running installations accumulate rows unbounded unless managed externally.
9. **Backup Scope & Atomicity:** Backup v2 excludes external installed targets (`external_targets_included: false`). Cross-store restores rely on pre-restore checkpoints and durable journal recovery rather than cross-filesystem OS ACID transactions.
10. **Clean-Room Wheel Build Offline Limitation:** Local `.venv` contains runtime + pytest packages without `build`/`setuptools`/`wheel` cached locally; wheel builds require either network access for PEP 517 isolation or pre-installed `setuptools` (`--no-build-isolation`).

## Restore verification (2026-12-23)

Linux Python 3.12.16: CLI smoke (version/help/analyze/static evaluator/compatibility matrix), compileall, and final pytest suite 76/76 passed. One integration test was adapted to locate the installed executable in the active Python environment on Windows or POSIX, without changing its assertions. Hosted CI status is checked separately in GitHub Actions. Live APIs and Antigravity App UI remain unverified.
