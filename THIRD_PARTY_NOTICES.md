# Third-Party Notices & Reference Specifications

UASE draws architectural inspiration and open standard compatibility from:

1. **Agent Skills Specification (`agentskills.io`)** — Open standard for `SKILL.md` and `/.well-known/agent-skills/` discovery schema.
2. **Vercel `skills` (`vercel-labs/skills`, MIT License)** — Reference for `skills-sh-tree-v2` deterministic hashing specification, YAML-only frontmatter safety, and platform path mappings.
3. **Anthropic `skill-creator` (`anthropics/skills/skills/skill-creator`, Apache License 2.0)** — Reference for frontmatter validation rules, `.skill` packaging exclusions, evaluation JSON schemas (`evals.json`, `grading.json`, `benchmark.json`, `feedback.json`), and static Outputs/Benchmark review viewer UX patterns. UASE's `eval_viewer.py` uses a clean-room zero-CDN static HTML implementation so dataset content is HTML-escaped and never executed or loaded with remote scripts.
