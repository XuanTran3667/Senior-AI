# Examples

[`review-checklist`](skills/review-checklist/SKILL.md) is a minimal local Skill to try UASE's inspection and static evaluation without a network service or API key.

From the repository root with the package installed:

```bash
uase analyze examples/skills/review-checklist --json
uase test run examples/skills/review-checklist --runner static --json
uase compatibility matrix examples/skills/review-checklist
```

This example is a documentation review procedure, not an autonomous executable. Static evaluation is not a claim of functional verification.
