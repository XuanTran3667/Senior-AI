"""Model-independent GenerationProvider interfaces and default local implementations."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, Field


from uase.core.frontmatter import parse_and_validate_frontmatter


def normalize_skill_name(raw: str) -> str:
    """Normalize an arbitrary title into valid kebab-case skill name (<=64 chars)."""
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug[:64].strip("-")) or "custom-skill"


class SkillCreationRequest(BaseModel):
    """Structured specification passed to any GenerationProvider."""

    name: str
    mode: str  # prompt | repository | documentation | workflow | multi_source
    goal: str
    triggers: list[str] = Field(default_factory=list)
    output_format: str = "Structured Markdown report or verified workspace changes"
    license: str | None = "MIT"
    compatible_platforms: list[str] = Field(default_factory=lambda: ["agentskills.io", "antigravity"])
    context_sections: dict[str, str] = Field(default_factory=dict)
    extracted_steps: list[str] = Field(default_factory=list)
    extracted_dependencies: list[str] = Field(default_factory=list)
    include_eval_skeleton: bool = True


class GeneratedSkillDraft(BaseModel):
    """In-memory skill package produced before validation and export."""

    name: str
    skill_md: str
    references: dict[str, str] = Field(default_factory=dict)
    assets: dict[str, str] = Field(default_factory=dict)
    scripts: dict[str, str] = Field(default_factory=dict)
    evals_json: dict[str, Any] | None = None
    provider_id: str
    generation_mode: str = "offline_template"  # offline_template | model_assisted | model_assisted_fallback_to_offline
    quality_status: str = "unverified_draft"
    warnings: list[str] = Field(default_factory=list)


@runtime_checkable
class GenerationProvider(Protocol):
    """Model-agnostic protocol enabling Gemini, Claude, OpenAI, or offline template generation."""

    provider_id: str

    def generate(self, request: SkillCreationRequest) -> GeneratedSkillDraft:
        """Produce a complete skill draft from a structured creation request."""
        ...


class TemplateGenerationProvider:
    """Deterministic, zero-API offline generator producing agentskills.io-compliant drafts."""

    provider_id = "local_template"

    @staticmethod
    def _build_description(request: SkillCreationRequest) -> str:
        goal_clean = request.goal.strip().rstrip(".")
        trigger_text = (
            ", ".join(request.triggers)
            if request.triggers
            else f"tasks related to {goal_clean or request.name}"
        )
        prefix = f"{goal_clean}. " if goal_clean else f"Skill for {request.name}. "
        desc = f"{prefix}Use this skill whenever the user asks about {trigger_text}."
        desc = desc.replace("<", "").replace(">", "")
        if len(desc) > 1024:
            desc = desc[:1021].rstrip() + "..."
        return desc

    @staticmethod
    def _build_evals(skill_name: str, request: SkillCreationRequest) -> dict[str, Any]:
        sample_prompt = (
            request.triggers[0]
            if request.triggers
            else f"Help me accomplish: {request.goal}"
        )
        return {
            "skill_name": skill_name,
            "evals": [
                {
                    "id": 1,
                    "prompt": sample_prompt,
                    "expected_output": request.output_format,
                    "files": [],
                    "expectations": [
                        "Follows the documented steps in SKILL.md",
                        f"Produces output matching: {request.output_format}",
                    ],
                }
            ],
        }

    def generate(self, request: SkillCreationRequest) -> GeneratedSkillDraft:
        """Generate a progressive-disclosure SKILL.md and supporting reference files."""
        skill_name = normalize_skill_name(request.name)
        description = self._build_description(request)

        references: dict[str, str] = {}
        ref_links: list[str] = []
        for idx, (section_title, content) in enumerate(request.context_sections.items(), start=1):
            base_slug = normalize_skill_name(section_title) or f"context-{idx}"
            rel_ref = f"{base_slug}.md"
            suffix = 2
            while rel_ref in references:
                rel_ref = f"{base_slug}-{suffix}.md"
                suffix += 1
            references[rel_ref] = f"# {section_title}\n\n{content.strip()}\n"
            ref_links.append(f"- [{section_title}](references/{rel_ref})")

        steps = request.extracted_steps or [
            f"Clarify user inputs, constraints, and target output ({request.output_format}).",
            "Consult bundled reference documentation in `references/` before acting if domain details are needed.",
            "Execute the procedure deterministically without skipping validation.",
            "Verify the final output against the acceptance criteria and report any unverified assumptions.",
        ]
        steps_md = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, start=1))

        fm_lines = [
            "---",
            f"name: {skill_name}",
            f"description: {json.dumps(description)}",
        ]
        if request.license:
            fm_lines.append(f"license: {request.license}")
        if request.extracted_dependencies:
            compat = f"Dependencies/Tools: {', '.join(request.extracted_dependencies[:8])}"
            fm_lines.append(f"compatibility: {json.dumps(compat[:500])}")
        fm_lines.extend([
            "metadata:",
            f"  creation_mode: {json.dumps(request.mode)}",
            f"  platforms: {json.dumps(', '.join(request.compatible_platforms))}",
            "---",
        ])

        body_parts = [
            f"# {skill_name.replace('-', ' ').title()}",
            "",
            f"## Goal\n{request.goal.strip()}",
            "",
            f"## Procedure\n{steps_md}",
            "",
            f"## Output Format\n{request.output_format}",
            "",
            "## Verification Checklist",
            "- Confirm all required inputs and paths exist before modifying files.",
            "- Distinguish verified facts from assumptions in the final response.",
        ]
        if ref_links:
            body_parts.extend(["", "## References", *ref_links])

        skill_md = "\n".join(fm_lines) + "\n\n" + "\n".join(body_parts).strip() + "\n"
        lines = skill_md.splitlines()
        warnings: list[str] = []
        if len(lines) > 500:
            warnings.append("Generated SKILL.md exceeded 500 lines; consider splitting sections.")

        return GeneratedSkillDraft(
            name=skill_name,
            skill_md=skill_md,
            references=references,
            evals_json=self._build_evals(skill_name, request) if request.include_eval_skeleton else None,
            provider_id=self.provider_id,
            generation_mode="offline_template",
            quality_status="unverified_draft",
            warnings=warnings,
        )


def _redact_secret(message: str, secret: str | None) -> str:
    """Remove any secret token or query-string key/token from error messages."""
    cleaned = message
    if secret:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", cleaned)
    cleaned = re.sub(r"(?i)([?&](?:key|token|api_key)=)[^&\s]+", r"\1[REDACTED]", cleaned)
    return cleaned


class ModelEndpointGenerationProvider:
    """Optional model-agnostic HTTP JSON provider (OpenAI-compatible / Gemini / Anthropic proxy).

    Falls back safely to TemplateGenerationProvider if no API key or endpoint is configured.
    """

    provider_id = "model_endpoint"

    def __init__(
        self,
        endpoint_url: str | None = None,
        model: str | None = None,
        api_key_env: str = "UASE_LLM_API_KEY",
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url or os.environ.get("UASE_LLM_ENDPOINT")
        self.model = model or os.environ.get("UASE_LLM_MODEL", "default")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self._client = client
        self._fallback = TemplateGenerationProvider()

    def build_prompt_payload(self, request: SkillCreationRequest) -> dict[str, Any]:
        """Construct a vendor-neutral chat-completions style prompt payload."""
        system_msg = (
            "You are an AI Skills Architect. Generate a concise SKILL.md (<500 lines) "
            "following agentskills.io YAML frontmatter (name, description, optional license/compatibility)."
        )
        user_msg = (
            f"Skill Name: {request.name}\n"
            f"Mode: {request.mode}\n"
            f"Goal: {request.goal}\n"
            f"Triggers: {request.triggers}\n"
            f"Output Format: {request.output_format}\n"
            f"Extracted Steps: {request.extracted_steps}\n"
            f"Context Keys: {list(request.context_sections.keys())}\n"
        )
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.2,
        }

    def generate(self, request: SkillCreationRequest) -> GeneratedSkillDraft:
        """Call configured endpoint if available; otherwise degrade gracefully to local template."""
        draft = self._fallback.generate(request)
        api_key = os.environ.get(self.api_key_env)
        if not self.endpoint_url or not api_key:
            draft.generation_mode = "model_assisted_fallback_to_offline"
            draft.warnings.append(
                "No external model endpoint/key configured; generated using offline local_template."
            )
            return draft

        payload = self.build_prompt_payload(request)
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            if self._client is not None:
                resp = self._client.post(
                    self.endpoint_url, json=payload, headers=headers, timeout=self.timeout
                )
            else:
                resp = httpx.post(
                    self.endpoint_url, json=payload, headers=headers, timeout=self.timeout
                )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("Response JSON must be an object.")
            choices = data.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                content = choices[0].get("message", {}).get("content")
            else:
                content = data.get("content")

            if isinstance(content, str):
                fm = parse_and_validate_frontmatter(content.strip())
                if fm.valid:
                    return draft.model_copy(
                        update={
                            "skill_md": content.strip() + "\n",
                            "provider_id": f"{self.provider_id}:{self.model}",
                            "generation_mode": "model_assisted",
                            "quality_status": "unverified_draft",
                        }
                    )
                draft.generation_mode = "model_assisted_fallback_to_offline"
                draft.warnings.append(
                    f"Model output failed frontmatter validation ({'; '.join(fm.errors)}); fell back to local_template."
                )
                return draft

            draft.generation_mode = "model_assisted_fallback_to_offline"
            draft.warnings.append(
                "Model response lacked valid string content; fell back to local_template."
            )
            return draft
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            safe_err = _redact_secret(str(exc), api_key)
            draft.generation_mode = "model_assisted_fallback_to_offline"
            draft.warnings.append(
                f"External model call failed ({safe_err}); fell back to local_template."
            )
            return draft
