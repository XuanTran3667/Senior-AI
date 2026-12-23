"""Module 5 — 4-Tier Skills Testing, Controlled Evaluation, Benchmarking, and Regression Detection."""

from __future__ import annotations

import json
import math
import re
from enum import Enum
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from uase.adapters.runners import (
    AssertionGrade,
    EvalCase,
    EvalDataset,
    EvalRunnerAdapter,
    RunnerExecutionResult,
    StaticRunner,
)
from uase.core.frontmatter import parse_and_validate_frontmatter
from uase.core.models import AnalysisReport, utc_now_iso
from uase.modules.analyzer import analyze_skill_directory
from uase.security.path_guard import PathSafetyError, ensure_within_base


class EvalStatus(str, Enum):
    """Explicit evaluation states preventing false functional verification claims."""

    STRUCTURALLY_VALID = "structurally_valid"
    QUALITY_REVIEWED = "quality_reviewed"
    BEHAVIOR_TESTED = "behavior_tested"
    VERIFIED_FUNCTIONAL = "verified_functional"
    FAILED = "failed"
    UNVERIFIED = "unverified"


class TierFinding(BaseModel):
    """Individual issue detected during L1/L2 evaluation."""

    tier: str
    code: str
    severity: str  # info | warning | error
    message: str


class L1StructuralResult(BaseModel):
    """Tier 1: Frontmatter, directory structure, required files, and link integrity."""

    passed: bool
    skill_name: str
    frontmatter_valid: bool
    broken_links: list[str] = Field(default_factory=list)
    findings: list[TierFinding] = Field(default_factory=list)


class L2QualityResult(BaseModel):
    """Tier 2: Contradictions, vagueness, trigger scope, permissions, dependencies, and static security."""

    passed: bool
    contradictions: list[str] = Field(default_factory=list)
    missing_or_vague: list[str] = Field(default_factory=list)
    trigger_scope_ok: bool = True
    security_passed: bool = False
    findings: list[TierFinding] = Field(default_factory=list)


class L3FunctionalResult(BaseModel):
    """Tier 3: Controlled functional evaluation results across eval cases."""

    executed_any: bool
    passed: bool
    dataset_version: str | None = None
    runs: list[RunnerExecutionResult] = Field(default_factory=list)
    pass_rate: float = 0.0
    notes: list[str] = Field(default_factory=list)


class BenchmarkStats(BaseModel):
    """Aggregate statistics matching Anthropic benchmark.json summary structure."""

    mean: float
    stddev: float
    min: float
    max: float


class RegressionAlert(BaseModel):
    """Regression detected comparing current skill version against a baseline."""

    metric: str
    baseline_value: float
    current_value: float
    delta: float
    description: str


class L4BenchmarkResult(BaseModel):
    """Tier 4: Benchmark statistics, regression detection, and version comparison."""

    dataset_version: str
    skill_name: str
    skill_version: str
    baseline_label: str
    timestamp: str = Field(default_factory=utc_now_iso)
    with_skill_stats: dict[str, BenchmarkStats] = Field(default_factory=dict)
    baseline_stats: dict[str, BenchmarkStats] = Field(default_factory=dict)
    delta: dict[str, str] = Field(default_factory=dict)
    regressions: list[RegressionAlert] = Field(default_factory=list)
    judge_notes: list[str] = Field(default_factory=list)


class SkillEvaluationReport(BaseModel):
    """Complete 4-tier evaluation report for a Skill."""

    skill_name: str
    skill_path: str
    status: EvalStatus
    l1_structural: L1StructuralResult
    l2_quality: L2QualityResult | None = None
    l3_functional: L3FunctionalResult | None = None
    l4_benchmark: L4BenchmarkResult | None = None
    analysis: AnalysisReport | None = None


@runtime_checkable
class LlmJudgeAdapter(Protocol):
    """Optional advisory LLM-as-judge protocol (never replaces deterministic evidence)."""

    judge_id: str

    def judge(self, case: EvalCase, result: RunnerExecutionResult) -> list[AssertionGrade]:
        """Return advisory grades with explicit evidence/rationale."""
        ...


CONTRADICTION_PAIRS: tuple[tuple[re.Pattern[str], re.Pattern[str], str], ...] = (
    (
        re.compile(r"\balways\s+execute\b|\bmust\s+run\s+scripts?\b", re.IGNORECASE),
        re.compile(r"\bnever\s+execute\b|\bdo\s+not\s+run\s+scripts?\b", re.IGNORECASE),
        "Conflicting instructions on whether scripts should be executed.",
    ),
    (
        re.compile(r"\balways\s+overwrite\b", re.IGNORECASE),
        re.compile(r"\bnever\s+overwrite\b|\bdo\s+not\s+overwrite\b", re.IGNORECASE),
        "Conflicting instructions on overwriting existing files.",
    ),
    (
        re.compile(r"\bno\s+network\b|\boffline\s+only\b", re.IGNORECASE),
        re.compile(r"\bcurl\s+https?://|\bfetch\s+from\s+https?://", re.IGNORECASE),
        "Instructions claim offline/no-network mode while directing external HTTP fetches.",
    ),
)

VAGUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bTODO\b|\bTBD\b|\[insert\s+[^\]]+\]|\[add\s+your\s+[^\]]+\]", re.IGNORECASE),
    re.compile(r"\bhandle\s+appropriately\b|\bdo\s+the\s+rest\b", re.IGNORECASE),
)


def _compute_stats(values: list[float]) -> BenchmarkStats:
    if not values:
        return BenchmarkStats(mean=0.0, stddev=0.0, min=0.0, max=0.0)
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return BenchmarkStats(
        mean=round(mean, 4),
        stddev=round(math.sqrt(var), 4),
        min=round(min(values), 4),
        max=round(max(values), 4),
    )


def load_eval_dataset(skill_dir: Path, dataset_path: Path | None = None) -> EvalDataset | None:
    """Load versioned evals/evals.json safely within skill_dir or explicit path."""
    target = dataset_path
    if target is None:
        candidate = skill_dir / "evals" / "evals.json"
        if not candidate.is_file():
            return None
        target = candidate
    else:
        target = target.resolve()
        if not target.is_file():
            raise FileNotFoundError(f"Dataset file not found: {target}")

    raw = json.loads(target.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "evals" in raw:
        for item in raw.get("evals", []):
            if "assertions" not in item and "expectations" in item:
                item["assertions"] = item["expectations"]
    return EvalDataset.model_validate(raw)


class TestingService:
    """4-Tier Skill evaluation, benchmarking, and regression analysis service."""

    def evaluate_l1(self, skill_dir: Path, analysis: AnalysisReport | None = None) -> L1StructuralResult:
        """L1: Validate SKILL.md, YAML frontmatter, folder name match, and internal links."""
        root = skill_dir.resolve()
        rep = analysis or analyze_skill_directory(root)
        facts = rep.verified_facts
        findings: list[TierFinding] = []

        if not facts.has_skill_md:
            findings.append(TierFinding(tier="L1", code="L1-MISSING-SKILLMD", severity="error", message="SKILL.md not found."))
        for err in facts.frontmatter_errors:
            findings.append(TierFinding(tier="L1", code="L1-FRONTMATTER", severity="error", message=err))

        declared_name = str(facts.frontmatter_data.get("name") or "").strip()
        if declared_name and declared_name != root.name:
            findings.append(
                TierFinding(
                    tier="L1",
                    code="L1-NAME-MISMATCH",
                    severity="warning",
                    message=f"Directory name '{root.name}' differs from frontmatter name '{declared_name}'.",
                )
            )

        for broken in facts.broken_internal_links:
            findings.append(
                TierFinding(
                    tier="L1",
                    code="L1-BROKEN-LINK",
                    severity="error",
                    message=f"Broken internal reference: {broken}",
                )
            )

        passed = not any(f.severity == "error" for f in findings)
        return L1StructuralResult(
            passed=passed,
            skill_name=rep.skill_name,
            frontmatter_valid=facts.frontmatter_valid,
            broken_links=facts.broken_internal_links,
            findings=findings,
        )

    def evaluate_l2(self, skill_dir: Path, analysis: AnalysisReport | None = None) -> L2QualityResult:
        """L2: Detect instruction contradictions, vagueness, trigger gaps, permissions, and security issues."""
        root = skill_dir.resolve()
        rep = analysis or analyze_skill_directory(root)
        skill_md = root / "SKILL.md"
        raw = skill_md.read_text(encoding="utf-8", errors="replace") if skill_md.is_file() else ""
        fm = parse_and_validate_frontmatter(raw) if raw else None
        body = fm.body if fm else raw
        desc = str(fm.data.get("description") or "") if fm else ""

        findings: list[TierFinding] = []
        contradictions: list[str] = []
        vague: list[str] = []

        for p1, p2, msg in CONTRADICTION_PAIRS:
            if p1.search(body) and p2.search(body):
                contradictions.append(msg)
                findings.append(TierFinding(tier="L2", code="L2-CONTRADICTION", severity="error", message=msg))

        for vp in VAGUE_PATTERNS:
            for match in vp.findall(body):
                msg = f"Placeholder or vague instruction found: '{match}'"
                vague.append(msg)
                findings.append(TierFinding(tier="L2", code="L2-VAGUE", severity="warning", message=msg))

        if len(body.strip().splitlines()) < 3:
            msg = "SKILL.md body has fewer than 3 non-empty lines; instructions appear incomplete."
            vague.append(msg)
            findings.append(TierFinding(tier="L2", code="L2-SPARSE", severity="warning", message=msg))

        trigger_ok = any(p in desc.lower() for p in ("use when", "when the user", "when asked", "use this skill", "whenever"))
        if not trigger_ok:
            findings.append(
                TierFinding(
                    tier="L2",
                    code="L2-TRIGGER-SCOPE",
                    severity="warning",
                    message="Description lacks clear trigger conditions ('Use when...').",
                )
            )

        if not rep.security.passed:
            findings.append(
                TierFinding(
                    tier="L2",
                    code="L2-SECURITY",
                    severity="error",
                    message=f"Static security scan failed ({rep.security.risk_level}, {len(rep.security.findings)} finding(s)).",
                )
            )

        passed = rep.security.passed and len(contradictions) == 0
        return L2QualityResult(
            passed=passed,
            contradictions=contradictions,
            missing_or_vague=vague,
            trigger_scope_ok=trigger_ok,
            security_passed=rep.security.passed,
            findings=findings,
        )

    def evaluate_l3(
        self,
        skill_dir: Path,
        dataset: EvalDataset | None = None,
        runner: EvalRunnerAdapter | None = None,
        configuration: str = "with_skill",
        judge: LlmJudgeAdapter | None = None,
    ) -> L3FunctionalResult:
        """L3: Run eval dataset via controlled runner and compute evidence-backed pass rate."""
        ds = dataset or load_eval_dataset(skill_dir)
        if ds is None or not ds.evals:
            return L3FunctionalResult(
                executed_any=False,
                passed=False,
                dataset_version=ds.dataset_version if ds else None,
                notes=["No evaluation cases found in evals/evals.json."],
            )

        active_runner = runner or StaticRunner()
        runs: list[RunnerExecutionResult] = []
        total_assertions = 0
        passed_assertions = 0

        for case in ds.evals:
            # Verify any declared input files stay within skill_dir
            for rel_file in case.files:
                try:
                    ensure_within_base(skill_dir, skill_dir / rel_file)
                except PathSafetyError as exc:
                    runs.append(
                        RunnerExecutionResult(
                            eval_id=case.id,
                            eval_name=case.name or f"eval-{case.id}",
                            configuration=configuration,
                            runner_id=active_runner.runner_id,
                            executed=False,
                            assertions=[
                                AssertionGrade(
                                    text=f"Input file path safety ({rel_file})",
                                    passed=False,
                                    evidence=str(exc),
                                )
                            ],
                        )
                    )
                    total_assertions += 1
                    continue

            res = active_runner.run_case(skill_dir, case, configuration=configuration)
            if judge is not None and res.executed:
                advisory = judge.judge(case, res)
                for g in advisory:
                    res.assertions.append(g.model_copy(update={"source": "llm_judge"}))

            runs.append(res)
            for g in res.assertions:
                total_assertions += 1
                if g.passed:
                    passed_assertions += 1

        executed_any = any(r.executed for r in runs)
        pass_rate = round(passed_assertions / total_assertions, 4) if total_assertions > 0 else 0.0
        # Passed requires actual execution AND >= 80% deterministic assertions passing (never LLM-only)
        det_grades = [
            g for r in runs for g in r.assertions if g.source == "deterministic"
        ]
        det_ok = bool(det_grades) and all(g.passed for g in det_grades)
        functional_passed = executed_any and det_ok

        return L3FunctionalResult(
            executed_any=executed_any,
            passed=functional_passed,
            dataset_version=ds.dataset_version,
            runs=runs,
            pass_rate=pass_rate,
            notes=(
                []
                if executed_any
                else ["Cases staged/checked statically only; functional runtime not executed."]
            ),
        )

    def evaluate_l4_benchmark(
        self,
        skill_dir: Path,
        dataset: EvalDataset,
        runner: EvalRunnerAdapter,
        skill_version: str = "0.1.0",
        baseline_dir: Path | None = None,
        baseline_label: str = "without_skill",
        previous_benchmark: L4BenchmarkResult | None = None,
    ) -> L4BenchmarkResult:
        """L4: Run with-skill vs baseline benchmark and detect regressions against prior versions."""
        with_res = self.evaluate_l3(skill_dir, dataset=dataset, runner=runner, configuration="with_skill")
        base_target = baseline_dir or skill_dir
        base_res = self.evaluate_l3(base_target, dataset=dataset, runner=runner, configuration=baseline_label)

        def _run_rates(res: L3FunctionalResult) -> tuple[list[float], list[float]]:
            rates: list[float] = []
            durations: list[float] = []
            for r in res.runs:
                durations.append(r.duration_seconds)
                if r.assertions:
                    rates.append(sum(1 for g in r.assertions if g.passed) / len(r.assertions))
                else:
                    rates.append(1.0 if r.executed and r.exit_code == 0 else 0.0)
            return rates, durations

        w_rates, w_durs = _run_rates(with_res)
        b_rates, b_durs = _run_rates(base_res)

        w_rate_stats = _compute_stats(w_rates)
        b_rate_stats = _compute_stats(b_rates)
        w_dur_stats = _compute_stats(w_durs)
        b_dur_stats = _compute_stats(b_durs)

        rate_delta = round(w_rate_stats.mean - b_rate_stats.mean, 4)
        dur_delta = round(w_dur_stats.mean - b_dur_stats.mean, 4)

        regressions: list[RegressionAlert] = []
        if previous_benchmark is not None:
            prev_mean = previous_benchmark.with_skill_stats.get("pass_rate")
            if prev_mean and w_rate_stats.mean < prev_mean.mean:
                regressions.append(
                    RegressionAlert(
                        metric="pass_rate",
                        baseline_value=prev_mean.mean,
                        current_value=w_rate_stats.mean,
                        delta=round(w_rate_stats.mean - prev_mean.mean, 4),
                        description=(
                            f"Pass rate regressed from {prev_mean.mean} ({previous_benchmark.skill_version}) "
                            f"to {w_rate_stats.mean} ({skill_version})."
                        ),
                    )
                )

        return L4BenchmarkResult(
            dataset_version=dataset.dataset_version,
            skill_name=dataset.skill_name,
            skill_version=skill_version,
            baseline_label=baseline_label,
            with_skill_stats={"pass_rate": w_rate_stats, "duration_seconds": w_dur_stats},
            baseline_stats={"pass_rate": b_rate_stats, "duration_seconds": b_dur_stats},
            delta={
                "pass_rate": f"{rate_delta:+.4f}",
                "duration_seconds": f"{dur_delta:+.4f}",
            },
            regressions=regressions,
        )

    def evaluate_all(
        self,
        skill_dir: Path,
        dataset_path: Path | None = None,
        runner: EvalRunnerAdapter | None = None,
        baseline_dir: Path | None = None,
        previous_benchmark: L4BenchmarkResult | None = None,
        judge: LlmJudgeAdapter | None = None,
    ) -> SkillEvaluationReport:
        """Run L1 -> L2 -> L3 -> L4 pipeline and compute honest EvalStatus."""
        root = skill_dir.resolve()
        analysis = analyze_skill_directory(root)
        l1 = self.evaluate_l1(root, analysis=analysis)
        l2 = self.evaluate_l2(root, analysis=analysis)

        if not l1.passed or not l2.passed:
            return SkillEvaluationReport(
                skill_name=analysis.skill_name,
                skill_path=str(root),
                status=EvalStatus.FAILED,
                l1_structural=l1,
                l2_quality=l2,
                analysis=analysis,
            )

        ds = load_eval_dataset(root, dataset_path=dataset_path)
        l3 = self.evaluate_l3(root, dataset=ds, runner=runner, judge=judge)

        l4: L4BenchmarkResult | None = None
        if ds is not None and ds.evals and runner is not None and l3.executed_any:
            raw_metadata = analysis.verified_facts.frontmatter_data.get("metadata")
            meta = raw_metadata if isinstance(raw_metadata, dict) else {}
            ver = str(meta.get("version") or "0.1.0")
            l4 = self.evaluate_l4_benchmark(
                root,
                dataset=ds,
                runner=runner,
                skill_version=ver,
                baseline_dir=baseline_dir,
                previous_benchmark=previous_benchmark,
            )

        # Strict state assignment: NEVER upgrade to verified_functional without executed functional pass
        if l3.executed_any:
            if l3.passed and (l4 is None or len(l4.regressions) == 0):
                status = EvalStatus.VERIFIED_FUNCTIONAL
            else:
                status = EvalStatus.BEHAVIOR_TESTED if l3.pass_rate > 0 else EvalStatus.FAILED
        else:
            status = EvalStatus.QUALITY_REVIEWED if l2.passed else EvalStatus.STRUCTURALLY_VALID

        return SkillEvaluationReport(
            skill_name=analysis.skill_name,
            skill_path=str(root),
            status=status,
            l1_structural=l1,
            l2_quality=l2,
            l3_functional=l3,
            l4_benchmark=l4,
            analysis=analysis,
        )
