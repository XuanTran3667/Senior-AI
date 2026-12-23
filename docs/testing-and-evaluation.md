# Testing & Evaluation

UASE distinguishes **4-tier Skill evaluation** (evaluating user/external Skills via `TestingService`) from **UASE's own test suite** (`pytest`).

## 4-Tier Skill Evaluation (`src/uase/modules/testing.py`)

| Tier | Scope | Implementation |
|---|---|---|
| **L1 Structural** | `SKILL.md` presence, YAML frontmatter syntax/constraints, folder-vs-name match, broken internal links (`references/`, `scripts/`, etc.). | `TestingService.evaluate_l1()` |
| **L2 Quality & Security** | Conflicting instruction pairs (`CONTRADICTION_PAIRS`), placeholders/vague phrasing (`VAGUE_PATTERNS`), sparse body (`<3` lines), trigger phrase presence (`Use when...`), static security scan (`security.passed`). | `TestingService.evaluate_l2()` |
| **L3 Functional** | Evaluates `evals/evals.json` test cases via a pluggable `EvalRunnerAdapter` (`StaticRunner`, `HandoffRunner`, or gated `SubprocessRunner`), enforcing path containment on `case.files`. | `TestingService.evaluate_l3()` |
| **L4 Benchmark & Regression** | Compares `with_skill` vs baseline (`without_skill` or `baseline_dir`) pass rate & duration stats (`mean`, `stddev`, `min`, `max`), and emits `RegressionAlert` if pass rate drops below `previous_benchmark`. | `TestingService.evaluate_l4_benchmark()` |

### Evaluation Runners (`src/uase/adapters/runners/__init__.py`)
- **`StaticRunner` (`executed=False`):** Checks token/file evidence statically without executing scripts or calling an LLM.
- **`HandoffRunner` (`executed=False`):** Stages `handoff_task.json` and `outputs/` directories for agent-side execution/grading without paid APIs.
- **`SubprocessRunner` (`executed=True` when run):** Executes deterministic command steps with a stripped environment (`PATH`, `SYSTEMROOT`, etc., zero secret env vars), timeout (`15s` default), and output cap (`64 KiB`). Disabled by default unless `trusted=True` or `--approve-exec` AND static security scan passes.

### Honest `EvalStatus` Boundaries
- `StaticRunner` and `HandoffRunner` produce at most `EvalStatus.QUALITY_REVIEWED` (when L1 and L2 pass) — **never** `EvalStatus.VERIFIED_FUNCTIONAL`.
- `EvalStatus.VERIFIED_FUNCTIONAL` requires `L1` pass, `L2` pass, `L3` `executed_any=True` and deterministic assertions passing (and no L4 regressions if L4 ran). Advisory `LlmJudgeAdapter` grades (`source="llm_judge"`) never override deterministic failures.

## Static HTML Evaluation Viewer (`src/uase/modules/eval_viewer.py`)

`uase test run <skill_dir> --html-out review.html` generates a self-contained, zero-CDN HTML report with `html.escape()` applied to all dataset fields and `</` escaped inside embedded JSON so untrusted eval content cannot execute scripts.

## Running UASE's Automated Test Suite

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q
.\.venv\Scripts\python.exe -B -m compileall -q src/uase
```

- `tests/unit/` covers core security, frontmatter, hashing, storage/locking, discovery adapters (`MockTransport`), creator/editor, runners, compatibility/installer, and update monitor.
- `tests/integration/` covers Antigravity closed-loop E2E ([test_antigravity_e2e.py](../tests/integration/test_antigravity_e2e.py)) and all 7 integrated lifecycle workflows A–G (`test_eplus3_*.py`).
