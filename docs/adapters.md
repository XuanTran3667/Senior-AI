# Discovery & Update Source Adapters

UASE queries external ecosystems through normalized `SourceAdapter` implementations (`src/uase/adapters/sources/`) and keeps distinct `ResourceKind` types separated (`native_skill`, `agent_instruction`, `system_prompt`, `mcp_server`, `tool_plugin`, `workflow_template`, `framework_library`, `convertible_repo`).

## Discovery Source Adapters (8 Registered)

| Adapter ID | Target Ecosystem | Metadata & Classification | Error & Rate-Limit Behavior | Automated Test Status |
|---|---|---|---|---|
| `skills_sh` | `skills.sh/api/search` | Extracts `slug`, `source`, `installs`; classifies as `native_skill`; flags `license`, `version`, `updated_at`, `maintenance_status`, `functionality_summary` as unverified. Performs term-drop fallback for 2–6 word queries when `<10` hits. | Raises on primary HTTP error; ignores fallback sub-query `httpx.HTTPError`. | Tested via `httpx.MockTransport` (not live). |
| `github` | GitHub REST Search (`/search/repositories`) | Extracts `full_name`, SPDX license, stars/forks, `pushed_at`, `archived`; classifies repo into all 8 `ResourceKind`s; marks `version` and `compatible_platforms` unverified; uses `GITHUB_TOKEN` or `gh auth token` if present. | Raises on non-2xx HTTP status (isolated per-adapter by `DiscoveryService`). | Tested via `httpx.MockTransport` (not live). |
| `huggingface` | Hugging Face Hub (`/api/spaces`, `/api/datasets`, `/api/models`) | Extracts `likes`, `downloads`, `license:*` tags, `lastModified`; distinguishes `mcp_server`, `system_prompt`, `tool_plugin`, `framework_library`, `native_skill`. Optional `HF_TOKEN`. | Retries once on HTTP `429` (`Retry-After` capped at 3s); raises on persistent failure. | Tested via `httpx.MockTransport` (not live). |
| `gitlab` | GitLab REST v4 (`/api/v4/projects`) | Extracts `star_count`, `forks`, `license.key`, `archived`, `last_activity_at`; shares repo classifier; optional `GITLAB_TOKEN`. | Retries once on HTTP `429` (`Retry-After` capped at 3s); raises on persistent failure. | Tested via `httpx.MockTransport` (not live). |
| `mcp_registry` | Official MCP Registry (`/v0/servers`) | Strictly emits `ResourceKind.MCP_SERVER` (`compatible_platforms=["mcp"]`); extracts `version`, `repository.url`, official `_meta.status`/`updatedAt`. | Retries once on HTTP `429`; returns `[]` if query excludes `mcp_server`. | Tested via `httpx.MockTransport` (not live). |
| `awesome_web` | Curated Markdown lists (`local_files` & `list_urls`) | Parses Markdown bullet links under headings without executing code; classifies by section heading and text tokens. | Retries once on HTTP `429`; skips missing local files; raises on HTTP errors. | Tested via local Markdown fixtures (live default URL not called). |
| `well_known` | RFC 8615 `/.well-known/agent-skills/index.json` & `/.well-known/skills/index.json` | Emits `native_skill` entries with `compatible_platforms=["agentskills.io"]`; flags `license`, `version`, `updated_at` unverified. | Swallows `httpx.HTTPError`/`ValueError` per endpoint and tries fallback suffix. | Tested via `httpx.MockTransport` (not live). |
| `local_fs` | Local directories (`roots`) | Scans `SKILL.md` (`native_skill`) and `AGENTS.md`/`GEMINI.md`/`CLAUDE.md`/`copilot-instructions.md` (`agent_instruction`), skipping `.git`, `node_modules`, `.venv`. | Returns `[]` if root is missing. | Tested against real temporary filesystem fixtures. |

## Discovery Ranking & Filtering (`DiscoveryService`)

- **Isolation:** Exceptions in one adapter are recorded in `DiscoveryResult.errors[adapter_id]` without aborting other adapters.
- **Deduplication:** First-seen merge keyed by `candidate.id`.
- **Platform Status:** Tracks `compatible`, `incompatible`, or `unknown` per candidate. When `query.platform`/`query.platforms` is set, `incompatible` and `unknown` candidates are excluded unless `include_unknown_platform=True` (in which case `unknown` stays labeled `unknown`).
- **License Filter:** When `query.license` is set, candidates without a matching `item.license` (including `None`) are excluded.
- **Popularity Normalization:** Log-scaled adoption (`installs`/`downloads`, weight `0.55`) and endorsement (`stars`/`likes`, weight `0.45`) bounded to `[0.0, 1.0]`. Missing or malformed metrics stay neutral at `0.5`, and unmeasured sources reserve tail slots (`max(1, limit // 4)`) when `limit >= 4`.
- **Composability:** `annotate_composable_skills()` links `native_skill` and `mcp_server` candidates sharing domain tokens in `composable_with`.

## Update Monitor Adapters (`src/uase/modules/monitor.py`)

- `LocalPathUpdateAdapter`: Compares `tree_hash_v2` (as ETag), file SHA-256 hashes, frontmatter `metadata.version`, license, dependencies, and static security scan on local `file://` or directory paths.
- `GitHubUpdateAdapter`: Uses `If-None-Match` ETag headers (`304` -> `not_modified=True`), checks repo metadata, head commit SHA, and root `SKILL.md` static security (`scan_text`), handling `429` retry and malformed JSON cleanly.
- `GitLabUpdateAdapter`: Uses `If-None-Match` ETag headers (`304`), `429` retry, archived/stale checks.
