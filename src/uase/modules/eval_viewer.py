"""Offline, zero-CDN, XSS-safe static HTML Evaluation Viewer for Module 5 reports."""

from __future__ import annotations

import html
import json
from pathlib import Path

from uase.modules.testing import SkillEvaluationReport


def _safe_json_for_script(data: object) -> str:
    """Serialize JSON safely for embedding inside a <script type='application/json'> tag."""
    return json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")


def generate_static_eval_html(report: SkillEvaluationReport) -> str:
    """Render a self-contained static HTML review report without executing dataset content."""
    esc = html.escape
    status_badge = esc(report.status.value)
    skill_title = esc(report.skill_name)

    l1_rows = "".join(
        f"<tr><td>{esc(f.code)}</td><td>{esc(f.severity)}</td><td>{esc(f.message)}</td></tr>"
        for f in report.l1_structural.findings
    ) or "<tr><td colspan='3'>No L1 structural issues.</td></tr>"

    l2_rows = "".join(
        f"<tr><td>{esc(f.code)}</td><td>{esc(f.severity)}</td><td>{esc(f.message)}</td></tr>"
        for f in (report.l2_quality.findings if report.l2_quality else [])
    ) or "<tr><td colspan='3'>No L2 quality or static security issues.</td></tr>"

    runs_blocks: list[str] = []
    if report.l3_functional and report.l3_functional.runs:
        for run in report.l3_functional.runs:
            run_id = esc(f"eval-{run.eval_id}-{run.configuration}")
            assertions_html = "".join(
                f"<li class='{'pass' if g.passed else 'fail'}'>"
                f"<strong>{'PASS' if g.passed else 'FAIL'}</strong> [{esc(g.source)}] "
                f"{esc(g.text)}<br><small>Evidence: {esc(g.evidence)}</small></li>"
                for g in run.assertions
            ) or "<li>No assertions graded.</li>"

            stdout_block = esc(run.stdout) if run.stdout else "(empty)"
            stderr_block = esc(run.stderr) if run.stderr else "(empty)"
            notes_block = "<br>".join(esc(n) for n in run.notes)
            runs_blocks.append(
                f"""
                <div class="card" data-run-id="{run_id}">
                  <h3>{esc(run.eval_name)} <span class="pill">{esc(run.configuration)}</span>
                      <span class="pill">{esc(run.runner_id)}</span></h3>
                  <p>Executed: <strong>{run.executed}</strong> | Exit: <strong>{esc(str(run.exit_code))}</strong> |
                     Duration: <strong>{run.duration_seconds}s</strong> | Timed out: <strong>{run.timed_out}</strong></p>
                  <p class="muted">{notes_block}</p>
                  <h4>Assertions &amp; Evidence</h4>
                  <ul>{assertions_html}</ul>
                  <h4>Stdout</h4>
                  <pre>{stdout_block}</pre>
                  <h4>Stderr</h4>
                  <pre>{stderr_block}</pre>
                  <label>Reviewer Feedback:
                    <textarea class="fb-input" data-run-id="{run_id}" rows="2" placeholder="Enter review notes..."></textarea>
                  </label>
                </div>
                """
            )
    else:
        runs_blocks.append("<div class='card'><p>No L3 functional runs executed or staged.</p></div>")

    bench_html = "<p>No L4 benchmark run available.</p>"
    if report.l4_benchmark is not None:
        b = report.l4_benchmark
        reg_items = "".join(
            f"<li class='fail'>{esc(r.description)} (delta={r.delta})</li>"
            for r in b.regressions
        ) or "<li class='pass'>No regressions detected.</li>"
        bench_html = f"""
        <p>Dataset Version: <strong>{esc(b.dataset_version)}</strong> |
           Skill Version: <strong>{esc(b.skill_version)}</strong> |
           Baseline: <strong>{esc(b.baseline_label)}</strong></p>
        <p>Delta pass_rate: <strong>{esc(b.delta.get('pass_rate', 'n/a'))}</strong> |
           Delta duration_seconds: <strong>{esc(b.delta.get('duration_seconds', 'n/a'))}</strong></p>
        <ul>{reg_items}</ul>
        """

    embedded_json = _safe_json_for_script(report.model_dump())

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>UASE Eval Review — {skill_title}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; background: #f6f7f9; color: #1b1f23; }}
    header {{ background: #14171a; color: #fff; padding: 1rem 1.5rem; display: flex; justify-content: space-between; align-items: center; }}
    main {{ max-width: 1080px; margin: 1.5rem auto; padding: 0 1rem; display: grid; gap: 1rem; }}
    .card {{ background: #fff; border: 1px solid #d8dee4; border-radius: 8px; padding: 1rem 1.25rem; }}
    .pill {{ background: #eaeef2; color: #24292f; border-radius: 999px; padding: 0.15rem 0.6rem; font-size: 0.8rem; margin-left: 0.4rem; }}
    .status {{ background: #0969da; color: #fff; padding: 0.25rem 0.75rem; border-radius: 999px; font-weight: 600; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
    th, td {{ border-bottom: 1px solid #eaeef2; padding: 0.45rem; text-align: left; }}
    pre {{ background: #f6f8fa; border: 1px solid #d8dee4; padding: 0.75rem; border-radius: 6px; overflow-x: auto; white-space: pre-wrap; }}
    .pass {{ color: #1a7f37; }}
    .fail {{ color: #cf222e; }}
    .muted {{ color: #57606a; font-size: 0.9rem; }}
    textarea {{ width: 100%; margin-top: 0.35rem; padding: 0.5rem; font-family: inherit; }}
    button {{ background: #1f883d; color: #fff; border: none; padding: 0.6rem 1rem; border-radius: 6px; cursor: pointer; font-weight: 600; }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>UASE Static Evaluation Review: {skill_title}</h1>
      <div class="muted" style="color:#c9d1d9;">Offline zero-CDN report (dataset content escaped; no remote scripts)</div>
    </div>
    <span class="status">{status_badge}</span>
  </header>
  <main>
    <section class="card">
      <h2>L1 Structural &amp; L2 Static Quality</h2>
      <h3>L1 Structural (passed={report.l1_structural.passed})</h3>
      <table><thead><tr><th>Code</th><th>Severity</th><th>Message</th></tr></thead><tbody>{l1_rows}</tbody></table>
      <h3>L2 Quality &amp; Static Security (passed={report.l2_quality.passed if report.l2_quality else False})</h3>
      <table><thead><tr><th>Code</th><th>Severity</th><th>Message</th></tr></thead><tbody>{l2_rows}</tbody></table>
    </section>
    <section class="card">
      <h2>L4 Benchmark &amp; Regression</h2>
      {bench_html}
    </section>
    <section>
      <h2>L3 Functional Runs &amp; Review Feedback</h2>
      {''.join(runs_blocks)}
    </section>
    <section class="card">
      <button type="button" id="export-btn">Download feedback.json</button>
    </section>
  </main>
  <script type="application/json" id="uase-report-data">{embedded_json}</script>
  <script>
    document.getElementById("export-btn").addEventListener("click", function () {{
      var inputs = document.querySelectorAll(".fb-input");
      var reviews = [];
      for (var i = 0; i < inputs.length; i++) {{
        reviews.push({{
          run_id: inputs[i].getAttribute("data-run-id"),
          feedback: inputs[i].value || "",
          timestamp: new Date().toISOString()
        }});
      }}
      var payload = JSON.stringify({{ reviews: reviews, status: "complete" }}, null, 2);
      var blob = new Blob([payload], {{ type: "application/json" }});
      var link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "feedback.json";
      link.click();
    }});
  </script>
</body>
</html>
"""


def write_static_eval_html(report: SkillEvaluationReport, output_path: Path) -> Path:
    """Write the static HTML evaluation viewer file to output_path."""
    dest = output_path.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(generate_static_eval_html(report), encoding="utf-8")
    return dest
