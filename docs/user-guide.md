# User Guide

This guide walks through the core UASE lifecycle using isolated data directories (`--data-dir` or `UASE_DATA_DIR`).

## 1. Discover & Analyze External Skills

Query one or more adapters and keep platform compatibility explicit:

```bash
uase discover "pytest" --sources github,skills_sh,local_fs --platform antigravity --json
```

- When `--platform` is specified, items with incompatible or `unknown` platform metadata are excluded by default (`filtered_unknown_platform_count` reports how many were hidden).
- Pass `--include-unknown-platform` to inspect unverified-platform candidates explicitly labeled `unknown`.

Before trusting any local directory, run static analysis:

```bash
uase analyze ./path/to/skill --json
```

Inspect `verified_facts` (frontmatter validity, broken internal links, skill vs. `parent_repo_license`, `tree_hash_v2`) separately from heuristic `assessments` and `security.findings`.

## 2. Create & Improve Skills

Generate a progressive-disclosure Skill from documentation or a workflow file:

```bash
uase create from-docs my-skill --goal "Verify deployment configs" --doc guide.md --out ./staging --json
uase create from-workflow .github/workflows/ci.yml --out ./staging --json
```

Optimize an existing Skill (automatically creates a snapshot first), compare before/after read-only, and rollback if needed:

```bash
uase edit optimize ./staging/my-skill --data-dir ./uase-data
uase edit diff ./before-dir ./after-dir --json
uase edit rollback ./uase-data/backups/edits/my-skill/<snapshot> --target ./staging/my-skill --data-dir ./uase-data
```

## 3. Evaluate (4 Tiers)

Run structural (`L1`), quality/security (`L2`), and static `L3` evaluation without executing scripts:

```bash
uase test run ./staging/my-skill --runner static --html-out ./eval_review.html --json
```

- Static evaluation stops at `quality_reviewed` and never claims `verified_functional`.
- `HandoffRunner` (`--runner handoff --handoff-dir <dir>`) stages isolated `handoff_task.json` bundles for agent review.
- `SubprocessRunner` (`--runner subprocess`) is blocked unless `--approve-exec` is explicitly passed and the static security scan passes.

## 4. Check Compatibility & Install Safely

Inspect the compatibility matrix across all 11 documented platforms:

```bash
uase compatibility matrix ./staging/my-skill
uase compatibility check ./staging/my-skill --platform antigravity --json
```

Always preview before installing, then apply explicitly to project scope:

```bash
uase install preview ./staging/my-skill --platform antigravity --workspace ./my-project --data-dir ./uase-data
uase install apply ./staging/my-skill --platform antigravity --workspace ./my-project --apply --data-dir ./uase-data
uase install verify ./my-project/.agents/skills/my-skill --platform antigravity
```

- `install apply` defaults to `--dry-run`.
- Global installs require `--scope global --allow-global`.
- Converting `.mdc`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, or `copilot-instructions.md` requires `--allow-conversion`.
- `install uninstall` removes only UASE-managed files listed in `.uase-install-manifest.json`, preserving unmanaged user files.

## 5. Registry, Update Monitoring & Backup/Restore

```bash
uase registry add ./staging/my-skill --version 1.0.0 --tags qa,docs --data-dir ./uase-data
uase registry search "deployment" --tag qa --data-dir ./uase-data --json
uase update check my-skill --data-dir ./uase-data
uase registry export my-skill ./my-skill.bundle.zip --data-dir ./uase-data
uase registry backup --dest ./uase-backup.zip --data-dir ./uase-data
```

- `update check` is read-only and never overwrites stored or installed Skills.
- `registry import` rejects duplicate IDs (`overwrite=False` default), hash mismatches (`allow_hash_mismatch=False`), and security findings (`allow_flagged=False`) unless explicitly overridden.
- After `registry restore`, machine-local external installation records are marked `revalidation_required=True` until explicitly verified via `SafeInstaller.revalidate_installation()`.
