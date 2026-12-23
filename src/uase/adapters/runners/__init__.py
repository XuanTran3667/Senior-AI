"""Windows-compatible EvalRunner adapters for Module 5 functional evaluation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from uase.core.models import utc_now_iso
from uase.security.scanner import scan_skill_directory


class EvalCase(BaseModel):
    """Single functional evaluation case inside a versioned dataset."""

    id: int | str
    name: str = ""
    prompt: str
    expected_output: str = ""
    files: list[str] = Field(default_factory=list)
    assertions: list[str] = Field(default_factory=list)
    command: list[str] | None = None  # Optional deterministic command for controlled SubprocessRunner


class EvalDataset(BaseModel):
    """Versioned evaluation dataset stored in evals/evals.json."""

    skill_name: str
    dataset_version: str = "1.0.0"
    evals: list[EvalCase] = Field(default_factory=list)


class AssertionGrade(BaseModel):
    """Evidence-backed pass/fail grade for a single assertion."""

    text: str
    passed: bool
    evidence: str
    source: str = "deterministic"  # deterministic | llm_judge | human_review


class RunnerExecutionResult(BaseModel):
    """Normalized execution output from any EvalRunnerAdapter."""

    eval_id: int | str
    eval_name: str
    configuration: str = "with_skill"  # with_skill | without_skill | baseline
    runner_id: str
    executed: bool
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False
    truncated: bool = False
    assertions: list[AssertionGrade] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SubprocessSecurityError(PermissionError):
    """Raised when SubprocessRunner refuses untrusted or unapproved execution."""


@runtime_checkable
class EvalRunnerAdapter(Protocol):
    """Platform-independent protocol for executing or staging skill evaluation cases."""

    runner_id: str

    def run_case(
        self,
        skill_dir: Path,
        case: EvalCase,
        configuration: str = "with_skill",
    ) -> RunnerExecutionResult:
        """Run or prepare a single evaluation case."""
        ...


class StaticRunner:
    """Zero-execution runner evaluating deterministic structural/content expectations."""

    runner_id = "static_runner"

    def run_case(
        self,
        skill_dir: Path,
        case: EvalCase,
        configuration: str = "with_skill",
    ) -> RunnerExecutionResult:
        """Evaluate static assertions against SKILL.md and bundled files without running code."""
        t0 = time.monotonic()
        skill_md = skill_dir / "SKILL.md"
        skill_text = skill_md.read_text(encoding="utf-8", errors="replace") if skill_md.is_file() else ""
        lower_text = skill_text.lower()

        grades: list[AssertionGrade] = []
        for assertion in case.assertions:
            a_lower = assertion.lower()
            if "skill.md" in a_lower or "instructions" in a_lower:
                passed = len(skill_text.strip()) > 0
                ev = f"SKILL.md present ({len(skill_text)} chars)" if passed else "SKILL.md missing"
            elif "file" in a_lower or "script" in a_lower or "reference" in a_lower:
                missing_files = [f for f in case.files if not (skill_dir / f).exists()]
                passed = len(missing_files) == 0 and (
                    len(case.files) > 0 or (skill_dir / "scripts").is_dir() or (skill_dir / "references").is_dir()
                )
                ev = "Referenced resources exist" if passed else f"Missing files: {missing_files}"
            else:
                tokens = [tok for tok in a_lower.split() if len(tok) > 4]
                matched = [tok for tok in tokens if tok in lower_text]
                passed = len(matched) >= max(1, len(tokens) // 3) if tokens else False
                ev = (
                    f"Static text match ({len(matched)}/{len(tokens)} keywords in SKILL.md); runtime behavior NOT executed"
                    if passed
                    else "Insufficient static evidence in SKILL.md; requires live functional runner"
                )
            grades.append(AssertionGrade(text=assertion, passed=passed, evidence=ev, source="deterministic"))

        return RunnerExecutionResult(
            eval_id=case.id,
            eval_name=case.name or f"eval-{case.id}",
            configuration=configuration,
            runner_id=self.runner_id,
            executed=False,
            duration_seconds=round(time.monotonic() - t0, 4),
            assertions=grades,
            notes=[
                "StaticRunner does not execute scripts or invoke an LLM; functional runtime behavior remains unverified."
            ],
        )


class HandoffRunner:
    """Antigravity handoff runner generating isolated prompt/grading bundles without paid APIs."""

    runner_id = "antigravity_handoff"

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = workspace_dir.resolve()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    def run_case(
        self,
        skill_dir: Path,
        case: EvalCase,
        configuration: str = "with_skill",
    ) -> RunnerExecutionResult:
        """Stage a self-contained handoff task directory for Antigravity agent/subagent execution."""
        t0 = time.monotonic()
        case_slug = f"eval-{case.id}-{configuration}"
        case_dir = self.workspace_dir / case_slug
        (case_dir / "outputs").mkdir(parents=True, exist_ok=True)

        handoff_payload = {
            "eval_id": case.id,
            "eval_name": case.name or case_slug,
            "configuration": configuration,
            "skill_path": str(skill_dir.resolve()) if configuration != "without_skill" else None,
            "prompt": case.prompt,
            "expected_output": case.expected_output,
            "input_files": case.files,
            "assertions": case.assertions,
            "outputs_dir": str((case_dir / "outputs").resolve()),
            "created_at": utc_now_iso(),
            "instructions": (
                "Execute the prompt using the specified skill (or without skill for baseline), "
                "save outputs to outputs_dir, and record assertion grades with evidence in grading.json."
            ),
        }
        manifest_path = case_dir / "handoff_task.json"
        manifest_path.write_text(json.dumps(handoff_payload, indent=2), encoding="utf-8")

        return RunnerExecutionResult(
            eval_id=case.id,
            eval_name=case.name or case_slug,
            configuration=configuration,
            runner_id=self.runner_id,
            executed=False,
            duration_seconds=round(time.monotonic() - t0, 4),
            assertions=[],
            notes=[
                f"Staged Antigravity handoff task at {manifest_path}. Pending agent execution and grading.json."
            ],
        )


def _clean_minimal_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build a stripped environment without user API keys, tokens, or credentials."""
    allowed_keys = ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "LANG", "LC_ALL")
    env: dict[str, str] = {}
    for key in allowed_keys:
        val = os.environ.get(key)
        if val:
            env[key] = val
    env["UASE_CONTROLLED_RUN"] = "1"
    env["NO_COLOR"] = "1"
    if extra_env:
        for k, v in extra_env.items():
            upper = k.upper()
            if any(tok in upper for tok in ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH")):
                continue
            env[k] = v
    return env


def _read_stream_capped(stream: Any, limit_bytes: int, sink: list[bytes], truncated_flag: list[bool]) -> None:
    """Thread target reading pipe bytes up to limit_bytes without POSIX select.select."""
    total = 0
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            remaining = limit_bytes - total
            if remaining > 0:
                sink.append(chunk[:remaining])
                total += min(len(chunk), remaining)
            if len(chunk) > max(0, remaining):
                truncated_flag[0] = True
    finally:
        try:
            stream.close()
        except OSError:
            pass


class SubprocessRunner:
    """Windows-safe controlled subprocess runner (NOT an OS/kernel security sandbox).

    Disabled by default for untrusted sources: requires `trusted=True` or `explicit_approval=True`
    AND a clean static security scan unless explicitly overridden.
    """

    runner_id = "subprocess_controlled"

    def __init__(
        self,
        trusted: bool = False,
        explicit_approval: bool = False,
        timeout_seconds: float = 15.0,
        max_output_bytes: int = 65_536,
        disable_network_env: bool = True,
    ) -> None:
        self.trusted = trusted
        self.explicit_approval = explicit_approval
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.disable_network_env = disable_network_env

    def _assert_allowed(self, skill_dir: Path) -> None:
        if not self.trusted and not self.explicit_approval:
            raise SubprocessSecurityError(
                "SubprocessRunner is disabled by default for untrusted skills. "
                "Requires trusted=True or explicit_approval=True."
            )
        sec = scan_skill_directory(skill_dir)
        if not sec.passed:
            raise SubprocessSecurityError(
                f"SubprocessRunner blocked execution due to static security findings ({sec.risk_level})."
            )

    def run_case(
        self,
        skill_dir: Path,
        case: EvalCase,
        configuration: str = "with_skill",
    ) -> RunnerExecutionResult:
        """Execute a deterministic eval command in an isolated temp dir with stripped env and pipe caps."""
        self._assert_allowed(skill_dir)
        if not case.command:
            raise ValueError(f"EvalCase {case.id} has no deterministic 'command' specified.")

        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="uase_run_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            extra = {
                "TMP": str(tmp_path),
                "TEMP": str(tmp_path),
                "HOME": str(tmp_path),
                "USERPROFILE": str(tmp_path),
            }
            if self.disable_network_env:
                extra.update({
                    "HTTP_PROXY": "http://127.0.0.1:0",
                    "HTTPS_PROXY": "http://127.0.0.1:0",
                    "ALL_PROXY": "http://127.0.0.1:0",
                })

            cmd = [sys.executable if arg == "$PYTHON" else arg for arg in case.command]
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0

            proc = subprocess.Popen(
                cmd,
                cwd=str(tmp_path),
                env=_clean_minimal_env(extra),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )

            out_chunks: list[bytes] = []
            err_chunks: list[bytes] = []
            out_trunc = [False]
            err_trunc = [False]

            t_out = threading.Thread(
                target=_read_stream_capped,
                args=(proc.stdout, self.max_output_bytes, out_chunks, out_trunc),
                daemon=True,
            )
            t_err = threading.Thread(
                target=_read_stream_capped,
                args=(proc.stderr, self.max_output_bytes, err_chunks, err_trunc),
                daemon=True,
            )
            t_out.start()
            t_err.start()

            timed_out = False
            try:
                proc.wait(timeout=self.timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True,
                        check=False,
                    )
                else:
                    proc.kill()
                proc.wait(timeout=5)

            t_out.join(timeout=2)
            t_err.join(timeout=2)

            stdout = b"".join(out_chunks).decode("utf-8", errors="replace")
            stderr = b"".join(err_chunks).decode("utf-8", errors="replace")
            duration = round(time.monotonic() - t0, 4)

            grades: list[AssertionGrade] = []
            for assertion in case.assertions:
                a_lower = assertion.lower()
                if "exit" in a_lower and "0" in a_lower:
                    passed = (not timed_out) and proc.returncode == 0
                    ev = f"exit_code={proc.returncode}, timed_out={timed_out}"
                elif case.expected_output:
                    found = case.expected_output.lower() in stdout.lower()
                    passed = (not timed_out) and (proc.returncode == 0) and found
                    ev = (
                        f"Matched expected_output in stdout ({len(stdout)} chars)"
                        if found
                        else f"expected_output '{case.expected_output}' NOT found in stdout (got {len(stdout)} chars)"
                    )
                else:
                    passed = (not timed_out) and (proc.returncode == 0) and bool(stdout.strip())
                    ev = f"exit_code={proc.returncode}, stdout_len={len(stdout)}"
                grades.append(AssertionGrade(text=assertion, passed=passed, evidence=ev, source="deterministic"))

            return RunnerExecutionResult(
                eval_id=case.id,
                eval_name=case.name or f"eval-{case.id}",
                configuration=configuration,
                runner_id=self.runner_id,
                executed=True,
                exit_code=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=duration,
                timed_out=timed_out,
                truncated=out_trunc[0] or err_trunc[0],
                assertions=grades,
                notes=[
                    "Controlled subprocess execution (stripped env, temp cwd, timeout). "
                    "Not a kernel/OS sandbox."
                ],
            )
