"""Unit & integration tests for D2 Source Adapters (HuggingFace, GitLab, MCP Registry, AwesomeWeb)."""

from __future__ import annotations

from pathlib import Path

import httpx

from uase.adapters import DiscoveryQuery
from uase.adapters.sources.awesome_web import AwesomeWebAdapter
from uase.adapters.sources.gitlab import GitLabAdapter
from uase.adapters.sources.huggingface import HuggingFaceAdapter
from uase.adapters.sources.mcp_registry import McpRegistryAdapter
from uase.core.models import MaintenanceStatus, ResourceKind
from uase.modules.discovery import DiscoveryService


def test_huggingface_adapter_classifies_resources_and_handles_429() -> None:
    calls: dict[str, int] = {}

    def hf_transport(request: httpx.Request) -> httpx.Response:
        calls[request.url.path] = calls.get(request.url.path, 0) + 1
        if request.url.path == "/api/spaces" and calls[request.url.path] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if request.url.path == "/api/spaces":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "org/gradio-mcp-tool",
                        "tags": ["gradio", "license:apache-2.0"],
                        "likes": 45,
                        "lastModified": "2026-11-10T00:00:00Z",
                    }
                ],
            )
        if request.url.path == "/api/datasets":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "community/system-prompt-collection",
                        "tags": ["system-prompt", "license:mit"],
                        "likes": 80,
                        "downloads": 500,
                        "lastModified": "2026-10-01T00:00:00Z",
                    }
                ],
            )
        return httpx.Response(
            200,
            json=[
                {
                    "id": "team/coder-model",
                    "tags": ["transformers"],
                    "likes": 10,
                    "downloads": 1200,
                    "lastModified": "2023-01-01T00:00:00Z",
                }
            ],
        )

    adapter = HuggingFaceAdapter(client=httpx.Client(transport=httpx.MockTransport(hf_transport)))
    items = adapter.search(DiscoveryQuery(keywords="prompt", limit=10))
    by_id = {c.id: c for c in items}

    assert by_id["hf:spaces:org/gradio-mcp-tool"].resource_kind == ResourceKind.MCP_SERVER
    assert by_id["hf:spaces:org/gradio-mcp-tool"].origin_url == "https://huggingface.co/spaces/org/gradio-mcp-tool"
    assert by_id["hf:datasets:community/system-prompt-collection"].resource_kind == ResourceKind.SYSTEM_PROMPT
    assert by_id["hf:datasets:community/system-prompt-collection"].license == "mit"
    assert by_id["hf:models:team/coder-model"].resource_kind == ResourceKind.FRAMEWORK_LIBRARY
    assert by_id["hf:models:team/coder-model"].maintenance_status == MaintenanceStatus.STALE


def test_gitlab_adapter_classification_and_rate_limit() -> None:
    attempts = [0]

    def gl_transport(request: httpx.Request) -> httpx.Response:
        attempts[0] += 1
        if attempts[0] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(
            200,
            json=[
                {
                    "id": 101,
                    "name": "codex-skills-pack",
                    "path_with_namespace": "group/codex-skills-pack",
                    "description": "Reusable agent-skills package",
                    "web_url": "https://gitlab.com/group/codex-skills-pack",
                    "topics": ["agent-skills"],
                    "star_count": 32,
                    "forks_count": 4,
                    "archived": False,
                    "last_activity_at": "2026-11-15T00:00:00Z",
                    "license": {"key": "mit"},
                    "namespace": {"path": "group"},
                },
                {
                    "id": 102,
                    "name": "legacy-pipeline",
                    "path_with_namespace": "group/legacy-pipeline",
                    "description": "Old automation-template",
                    "web_url": "https://gitlab.com/group/legacy-pipeline",
                    "topics": ["workflow"],
                    "star_count": 5,
                    "archived": True,
                    "last_activity_at": "2021-05-01T00:00:00Z",
                },
            ],
        )

    adapter = GitLabAdapter(client=httpx.Client(transport=httpx.MockTransport(gl_transport)))
    items = adapter.search(DiscoveryQuery(keywords="skills", include_archived=True, limit=10))
    assert len(items) == 2
    assert items[0].resource_kind == ResourceKind.NATIVE_SKILL
    assert items[0].license == "MIT"
    assert items[1].resource_kind == ResourceKind.WORKFLOW_TEMPLATE
    assert items[1].maintenance_status == MaintenanceStatus.ARCHIVED


def test_mcp_registry_adapter_never_merges_into_native_skill() -> None:
    def mcp_transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "server": {
                            "name": "io.github.acme/postgres-mcp",
                            "description": "PostgreSQL schema and query MCP server",
                            "version": "1.2.0",
                            "repository": {"url": "https://github.com/acme/postgres-mcp"},
                        },
                        "_meta": {
                            "io.modelcontextprotocol.registry/official": {
                                "status": "active",
                                "updatedAt": "2026-11-20T00:00:00Z",
                            }
                        },
                    }
                ]
            },
        )

    adapter = McpRegistryAdapter(client=httpx.Client(transport=httpx.MockTransport(mcp_transport)))
    # Filtered out when searching strictly for NATIVE_SKILL
    assert adapter.search(DiscoveryQuery(keywords="postgres", resource_kinds=[ResourceKind.NATIVE_SKILL])) == []

    items = adapter.search(DiscoveryQuery(keywords="postgres"))
    assert len(items) == 1
    assert items[0].resource_kind == ResourceKind.MCP_SERVER
    assert items[0].origin_url == "https://github.com/acme/postgres-mcp"
    assert items[0].version == "1.2.0"


def test_awesome_web_adapter_and_discovery_error_isolation(tmp_path: Path) -> None:
    curated = tmp_path / "awesome.md"
    curated.write_text(
        (
            "# Awesome AI Resources\n\n"
            "## Agent Skills\n"
            "- [pdf-skill](https://github.com/example/pdf-skill) - Skill for PDF form extraction\n\n"
            "## MCP Servers\n"
            "- [sqlite-mcp](https://github.com/example/sqlite-mcp) - MCP server for SQLite queries\n\n"
            "## System Prompts\n"
            "- [reviewer-prompt](https://example.com/prompts/reviewer) - System prompt for code reviews\n"
        ),
        encoding="utf-8",
    )

    def broken_transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    awesome = AwesomeWebAdapter(list_urls=[], local_files=[curated])
    failing_gl = GitLabAdapter(client=httpx.Client(transport=httpx.MockTransport(broken_transport)))

    svc = DiscoveryService([awesome, failing_gl])
    res = svc.discover(DiscoveryQuery(keywords="sqlite", limit=10))
    assert "gitlab" in res.errors
    assert len(res.candidates) == 1
    assert res.candidates[0].resource_kind == ResourceKind.MCP_SERVER
    assert res.candidates[0].origin_url == "https://github.com/example/sqlite-mcp"

    res_all = svc.discover(DiscoveryQuery(keywords="", limit=10), sources=["awesome_web"])
    kinds = {c.name: c.resource_kind for c in res_all.candidates}
    assert kinds["pdf-skill"] == ResourceKind.NATIVE_SKILL
    assert kinds["sqlite-mcp"] == ResourceKind.MCP_SERVER
    assert kinds["reviewer-prompt"] == ResourceKind.SYSTEM_PROMPT
