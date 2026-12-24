"""Agent Trace Regression Kit.

Record golden AI agent traces, then regression-test what the agent
*does* (tool calls, arguments, approvals, budgets, final answer)
instead of only checking the text it produces. Pure standard library,
fully offline: traces are JSON files, compared locally or in CI.
"""

from .assertions import Finding
from .diff import ArgumentDrift, SequenceDiff, compare_arguments, diff_sequences
from .gate import (
    Comparison,
    Flakiness,
    analyse_flakiness,
    compare_traces,
    grade,
    score_findings,
)
from .models import (
    Policy,
    Step,
    Trace,
    TraceParseError,
    Usage,
    load_policy,
    load_trace,
    parse_policy,
    parse_trace,
)
from .report import render_flakiness_text, render_html, render_json, render_text

__version__ = "1.0.0"

__all__ = [
    "ArgumentDrift",
    "Comparison",
    "Finding",
    "Flakiness",
    "Policy",
    "SequenceDiff",
    "Step",
    "Trace",
    "TraceParseError",
    "Usage",
    "__version__",
    "analyse_flakiness",
    "compare_arguments",
    "compare_traces",
    "diff_sequences",
    "grade",
    "load_policy",
    "load_trace",
    "parse_policy",
    "parse_trace",
    "render_flakiness_text",
    "render_html",
    "render_json",
    "render_text",
    "score_findings",
]
