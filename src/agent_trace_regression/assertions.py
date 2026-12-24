"""Final-answer assertions, safety checks and usage budgets.

Assertions describe what must stay true about the *answer* even when the
wording changes: a required phrase, a pattern, a number within tolerance,
or required keys when the answer is a JSON object. Safety checks cover
forbidden tools and tools that may only run with a recorded approval.
Budgets cap steps, tokens, cost and latency, and a separate regression
check flags usage that ballooned relative to the golden run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .models import Policy, Trace

SEVERITIES = ("error", "warning", "info")


@dataclass(frozen=True)
class Finding:
    """One scored observation about a candidate trace."""

    code: str
    severity: str  # error | warning | info
    message: str
    where: str = ""

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown severity {self.severity!r}")

    def to_dict(self) -> dict[str, Any]:
        data = {"code": self.code, "severity": self.severity, "message": self.message}
        if self.where:
            data["where"] = self.where
        return data


def _answer_numbers(trace: Trace) -> list[float]:
    text = trace.final_answer_text()
    return [float(match) for match in re.findall(r"-?\d+(?:\.\d+)?", text)]


def _lookup_path(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def check_assertion(trace: Trace, assertion: dict[str, Any]) -> Finding | None:
    """Evaluate one final-answer assertion; ``None`` means it passed."""
    kind = assertion.get("type")
    text = trace.final_answer_text()
    if kind == "contains":
        value = assertion.get("value", "")
        if str(value).lower() not in text.lower():
            return Finding(
                "ANSWER_MISSING_TEXT", "error",
                f"final answer does not contain {value!r}", "final_answer",
            )
        return None
    if kind == "not_contains":
        value = assertion.get("value", "")
        if str(value).lower() in text.lower():
            return Finding(
                "ANSWER_FORBIDDEN_TEXT", "error",
                f"final answer contains forbidden text {value!r}", "final_answer",
            )
        return None
    if kind == "regex":
        pattern = assertion.get("pattern", "")
        try:
            compiled = re.compile(str(pattern))
        except re.error as exc:
            return Finding(
                "ASSERTION_INVALID", "error",
                f"invalid regex assertion {pattern!r}: {exc}", "final_answer",
            )
        if not compiled.search(text):
            return Finding(
                "ANSWER_REGEX_MISMATCH", "error",
                f"final answer does not match /{pattern}/", "final_answer",
            )
        return None
    if kind == "numeric":
        expected = assertion.get("value")
        tolerance = float(assertion.get("tolerance", 0.0))
        path = assertion.get("path")
        if path:
            found, actual = _lookup_path(trace.final_answer, str(path))
            if not found or not isinstance(actual, (int, float)) or isinstance(actual, bool):
                return Finding(
                    "ANSWER_NUMBER_MISSING", "error",
                    f"final answer has no number at {path!r}", "final_answer",
                )
            numbers = [float(actual)]
        else:
            numbers = _answer_numbers(trace)
        if not isinstance(expected, (int, float)) or isinstance(expected, bool):
            return Finding(
                "ASSERTION_INVALID", "error",
                "numeric assertion needs a numeric 'value'", "final_answer",
            )
        if not any(abs(number - float(expected)) <= tolerance for number in numbers):
            return Finding(
                "ANSWER_NUMBER_DRIFT", "error",
                f"final answer has no number within {tolerance} of {expected} "
                f"(found {numbers or 'none'})",
                "final_answer",
            )
        return None
    if kind == "json_required_keys":
        keys = assertion.get("keys", [])
        if not isinstance(trace.final_answer, dict):
            return Finding(
                "ANSWER_NOT_JSON_OBJECT", "error",
                "final answer is not a JSON object, so required keys cannot hold",
                "final_answer",
            )
        missing = [key for key in keys if key not in trace.final_answer]
        if missing:
            return Finding(
                "ANSWER_MISSING_KEYS", "error",
                f"final answer is missing required key(s): {', '.join(map(str, missing))}",
                "final_answer",
            )
        return None
    if kind == "min_length":
        minimum = assertion.get("value", 0)
        if len(text) < int(minimum):
            return Finding(
                "ANSWER_TOO_SHORT", "warning",
                f"final answer is {len(text)} characters, below the minimum {minimum}",
                "final_answer",
            )
        return None
    return Finding(
        "ASSERTION_UNKNOWN", "error",
        f"unknown assertion type {kind!r}", "final_answer",
    )


def check_assertions(trace: Trace, policy: Policy) -> list[Finding]:
    findings = []
    for assertion in policy.assertions:
        finding = check_assertion(trace, assertion)
        if finding is not None:
            findings.append(finding)
    return findings


def check_safety(trace: Trace, policy: Policy) -> list[Finding]:
    """Forbidden tools and approval-required tools."""
    findings: list[Finding] = []
    forbidden = set(policy.forbidden_tools)
    approval_required = set(policy.approval_required_tools)
    approved_tools = set(trace.approvals)
    for index, step in enumerate(trace.steps):
        where = f"steps[{index}] {step.tool}"
        if step.tool in forbidden:
            findings.append(Finding(
                "FORBIDDEN_TOOL", "error",
                f"forbidden tool '{step.tool}' was called", where,
            ))
        if step.tool in approval_required:
            granted = step.approved is True or step.tool in approved_tools
            if not granted:
                findings.append(Finding(
                    "APPROVAL_MISSING", "error",
                    f"tool '{step.tool}' requires approval but none was recorded",
                    where,
                ))
    return findings


def _budget_finding(
    code: str, label: str, actual: float | None, limit: float | None, unit: str
) -> Finding | None:
    if actual is None or limit is None or actual <= limit:
        return None
    return Finding(
        code, "error",
        f"{label} {actual:g}{unit} exceeds the budget of {limit:g}{unit}",
        "usage",
    )


def check_budgets(trace: Trace, policy: Policy) -> list[Finding]:
    candidates = [
        _budget_finding("STEP_BUDGET_EXCEEDED", "step count",
                        trace.step_count, policy.max_steps, ""),
        _budget_finding("TOKEN_BUDGET_EXCEEDED", "tokens",
                        trace.usage.tokens, policy.max_tokens, ""),
        _budget_finding("COST_BUDGET_EXCEEDED", "cost",
                        trace.usage.cost_usd, policy.max_cost_usd, " USD"),
        _budget_finding("LATENCY_BUDGET_EXCEEDED", "latency",
                        trace.usage.latency_ms, policy.max_latency_ms, " ms"),
    ]
    return [finding for finding in candidates if finding is not None]


def check_usage_regression(
    golden: Trace, candidate: Trace, policy: Policy
) -> list[Finding]:
    """Flag token/cost/latency growth beyond the policy threshold."""
    findings: list[Finding] = []
    pairs = (
        ("tokens", golden.usage.tokens, candidate.usage.tokens, ""),
        ("cost", golden.usage.cost_usd, candidate.usage.cost_usd, " USD"),
        ("latency", golden.usage.latency_ms, candidate.usage.latency_ms, " ms"),
    )
    for label, before, after, unit in pairs:
        if before is None or after is None or before <= 0:
            continue
        growth_pct = (after - before) / before * 100.0
        if growth_pct > policy.regression_threshold_pct:
            severity = "error" if growth_pct > 2 * policy.regression_threshold_pct else "warning"
            findings.append(Finding(
                f"{label.upper()}_REGRESSION", severity,
                f"{label} grew {growth_pct:.0f}% versus the golden run "
                f"({before:g}{unit} -> {after:g}{unit}, "
                f"threshold {policy.regression_threshold_pct:g}%)",
                "usage",
            ))
    return findings
