"""Human-readable text reports and a self-contained HTML report."""

from __future__ import annotations

import html
import json

from .gate import Comparison, Flakiness


def render_text(comparison: Comparison) -> str:
    lines = [
        "Agent trace regression report",
        "=============================",
        f"Task            : {comparison.golden.task or '(untitled)'}",
        f"Score           : {comparison.score}/100  (grade {comparison.grade})",
        f"Release gate    : {'PASS' if comparison.passed else 'FAIL'}"
        f"  (minimum score {comparison.policy.min_score}, no errors allowed)",
        f"Sequence match  : {comparison.sequence_similarity:.0%}",
        f"Golden tools    : {' -> '.join(comparison.golden.tool_sequence) or '(none)'}",
        f"Candidate tools : {' -> '.join(comparison.candidate.tool_sequence) or '(none)'}",
        f"Findings        : {len(comparison.errors)} error(s), "
        f"{len(comparison.warnings)} warning(s), {len(comparison.infos)} info",
        "",
    ]
    if not comparison.findings:
        lines.append("No findings. The candidate run matches the golden trace.")
    for finding in comparison.findings:
        where = f" [{finding.where}]" if finding.where else ""
        lines.append(
            f"[{finding.severity:<7}] {finding.code}{where}: {finding.message}"
        )
    return "\n".join(lines)


def render_flakiness_text(result: Flakiness) -> str:
    lines = [
        "Agent trace flakiness report",
        "============================",
        f"Runs               : {result.runs}",
        f"Passed             : {result.passed_runs} ({result.pass_rate:.0%})",
        f"Scores             : {', '.join(map(str, result.scores)) or '(none)'}",
        f"Mean / min score   : {result.mean_score:.1f} / {result.min_score}",
        f"Distinct sequences : {result.distinct_sequences}",
        f"Sequence stability : {result.sequence_stability:.0%}",
        f"Modal sequence     : {' -> '.join(result.modal_sequence) or '(none)'}",
        f"Verdict            : {result.verdict}",
    ]
    if result.tool_presence:
        lines.append("")
        lines.append("Tool presence across runs:")
        for tool, share in sorted(result.tool_presence.items()):
            lines.append(f"  {tool:<28} {share:.0%}")
    return "\n".join(lines)


def render_json(comparison: Comparison) -> str:
    return json.dumps(comparison.to_dict(), indent=2)


def _chips(tools: list[str]) -> str:
    if not tools:
        return '<span class="chip empty">no tool calls</span>'
    return "".join(
        f'<span class="chip">{html.escape(tool)}</span>' for tool in tools
    )


def render_html(comparison: Comparison) -> str:
    """A single self-contained HTML file: inline CSS, no external assets."""
    data = comparison.to_dict()
    status = "PASS" if comparison.passed else "FAIL"
    status_class = "pass" if comparison.passed else "fail"
    rows = "".join(
        "<tr>"
        f'<td><span class="badge {f.severity}">{f.severity}</span></td>'
        f"<td><code>{html.escape(f.code)}</code></td>"
        f"<td>{html.escape(f.where)}</td>"
        f"<td>{html.escape(f.message)}</td>"
        "</tr>"
        for f in comparison.findings
    ) or '<tr><td colspan="4">No findings. The candidate run matches the golden trace.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agent trace regression report</title>
<style>
  body {{ font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
         margin: 2rem auto; max-width: 880px; padding: 0 1rem; color: #17233b;
         background: #f6f8fc; }}
  .card {{ background: #ffffff; border: 1px solid #dbe3f0; border-radius: 14px;
           padding: 1.4rem 1.6rem; margin-bottom: 1.2rem;
           box-shadow: 0 2px 10px rgba(23, 35, 59, 0.06); }}
  h1 {{ font-size: 1.35rem; margin: 0 0 0.3rem; }}
  .task {{ color: #5a6a85; margin: 0 0 1rem; }}
  .score {{ font-size: 2.6rem; font-weight: 700; }}
  .bar {{ height: 12px; border-radius: 6px; background: #e4eaf4; overflow: hidden; }}
  .bar > div {{ height: 100%; width: {comparison.score}%;
                background: linear-gradient(90deg, #2563eb, #06b6d4); }}
  .gate {{ display: inline-block; padding: 0.25rem 0.8rem; border-radius: 999px;
           font-weight: 700; color: #ffffff; }}
  .gate.pass {{ background: #15803d; }} .gate.fail {{ background: #b91c1c; }}
  .chip {{ display: inline-block; background: #eef2ff; color: #3730a3;
           border: 1px solid #c7d2fe; border-radius: 999px;
           padding: 0.15rem 0.65rem; margin: 0.15rem 0.2rem 0.15rem 0;
           font-family: ui-monospace, monospace; font-size: 0.85rem; }}
  .chip.empty {{ background: #f1f5f9; color: #64748b; border-color: #e2e8f0; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.92rem; }}
  th, td {{ text-align: left; padding: 0.5rem 0.6rem;
            border-bottom: 1px solid #e4eaf4; vertical-align: top; }}
  .badge {{ padding: 0.1rem 0.55rem; border-radius: 999px; color: #ffffff;
            font-size: 0.78rem; font-weight: 700; text-transform: uppercase; }}
  .badge.error {{ background: #b91c1c; }} .badge.warning {{ background: #d97706; }}
  .badge.info {{ background: #2563eb; }}
  .meta {{ color: #5a6a85; font-size: 0.9rem; }}
</style>
</head>
<body>
  <div class="card">
    <h1>Agent trace regression report</h1>
    <p class="task">{html.escape(comparison.golden.task or "(untitled task)")}</p>
    <div class="score">{comparison.score}<span style="font-size:1.1rem;color:#5a6a85">/100 (grade {comparison.grade})</span></div>
    <div class="bar"><div></div></div>
    <p><span class="gate {status_class}">Release gate: {status}</span>
       <span class="meta">minimum score {comparison.policy.min_score}, no errors allowed;
       sequence match {comparison.sequence_similarity:.0%};
       {data["counts"]["errors"]} error(s), {data["counts"]["warnings"]} warning(s),
       {data["counts"]["info"]} info</span></p>
  </div>
  <div class="card">
    <h2>Golden tool sequence</h2>
    <p>{_chips(comparison.golden.tool_sequence)}</p>
    <h2>Candidate tool sequence</h2>
    <p>{_chips(comparison.candidate.tool_sequence)}</p>
  </div>
  <div class="card">
    <h2>Findings</h2>
    <table>
      <thead><tr><th>Severity</th><th>Code</th><th>Where</th><th>Detail</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
  </div>
  <p class="meta">Generated by agent-trace-regression-kit. Offline comparison of
  recorded traces; no agent was executed to produce this report.</p>
</body>
</html>
"""
