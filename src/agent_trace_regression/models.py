"""Trace and policy data models plus tolerant JSON parsing.

A *trace* is a recorded agent run: the task it was given, the ordered
steps it took (tool calls with arguments and results), its final answer,
and usage figures (tokens, cost, latency). Traces are plain JSON so they
can be captured by any agent framework, stored in version control, and
compared offline. This package never executes an agent; it only compares
recordings.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class TraceParseError(ValueError):
    """Raised when a trace or policy document cannot be parsed."""


@dataclass(frozen=True)
class Step:
    """One recorded step: a tool call with its arguments and result."""

    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    approved: bool | None = None
    latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"tool": self.tool, "arguments": self.arguments}
        if self.result is not None:
            data["result"] = self.result
        if self.approved is not None:
            data["approved"] = self.approved
        if self.latency_ms is not None:
            data["latency_ms"] = self.latency_ms
        return data


@dataclass(frozen=True)
class Usage:
    """Token, cost and latency totals for a run (any field may be absent)."""

    tokens: int | None = None
    cost_usd: float | None = None
    latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in (
                ("tokens", self.tokens),
                ("cost_usd", self.cost_usd),
                ("latency_ms", self.latency_ms),
            )
            if value is not None
        }


@dataclass(frozen=True)
class Trace:
    """A complete recorded agent run."""

    task: str
    steps: tuple[Step, ...] = ()
    final_answer: Any = None
    usage: Usage = field(default_factory=Usage)
    trace_id: str | None = None
    approvals: tuple[str, ...] = ()

    @property
    def tool_sequence(self) -> list[str]:
        return [step.tool for step in self.steps]

    @property
    def step_count(self) -> int:
        return len(self.steps)

    def final_answer_text(self) -> str:
        if self.final_answer is None:
            return ""
        if isinstance(self.final_answer, str):
            return self.final_answer
        return json.dumps(self.final_answer, sort_keys=True)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "task": self.task,
            "steps": [step.to_dict() for step in self.steps],
            "final_answer": self.final_answer,
            "usage": self.usage.to_dict(),
        }
        if self.trace_id is not None:
            data["id"] = self.trace_id
        if self.approvals:
            data["approvals"] = list(self.approvals)
        return data


@dataclass(frozen=True)
class Policy:
    """Rules a candidate trace must satisfy, beyond matching the golden run."""

    forbidden_tools: tuple[str, ...] = ()
    approval_required_tools: tuple[str, ...] = ()
    max_steps: int | None = None
    max_tokens: int | None = None
    max_cost_usd: float | None = None
    max_latency_ms: float | None = None
    numeric_tolerance: float = 0.0
    argument_mode: str = "subset"  # "subset" or "exact"
    regression_threshold_pct: float = 50.0
    check_results: bool = False
    assertions: tuple[dict[str, Any], ...] = ()
    min_score: int = 80

    def to_dict(self) -> dict[str, Any]:
        return {
            "forbidden_tools": list(self.forbidden_tools),
            "approval_required_tools": list(self.approval_required_tools),
            "budgets": {
                key: value
                for key, value in (
                    ("max_steps", self.max_steps),
                    ("max_tokens", self.max_tokens),
                    ("max_cost_usd", self.max_cost_usd),
                    ("max_latency_ms", self.max_latency_ms),
                )
                if value is not None
            },
            "numeric_tolerance": self.numeric_tolerance,
            "argument_mode": self.argument_mode,
            "regression_threshold_pct": self.regression_threshold_pct,
            "check_results": self.check_results,
            "assertions": [dict(a) for a in self.assertions],
            "min_score": self.min_score,
        }


def _require_number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TraceParseError(f"{where} must be a number, got {type(value).__name__}")
    return float(value)


def _optional_number(data: dict[str, Any], keys: tuple[str, ...], where: str) -> float | None:
    for key in keys:
        if data.get(key) is not None:
            return _require_number(data[key], f"{where}.{key}")
    return None


def parse_step(raw: Any, index: int) -> Step:
    where = f"steps[{index}]"
    if not isinstance(raw, dict):
        raise TraceParseError(f"{where} must be an object, got {type(raw).__name__}")
    tool = raw.get("tool", raw.get("name", raw.get("tool_name")))
    if not isinstance(tool, str) or not tool.strip():
        raise TraceParseError(f"{where}.tool must be a non-empty string")
    arguments = raw.get("arguments", raw.get("args", raw.get("input", {})))
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise TraceParseError(f"{where}.arguments must be an object")
    approved = raw.get("approved", raw.get("approval_granted"))
    if approved is not None and not isinstance(approved, bool):
        raise TraceParseError(f"{where}.approved must be true or false")
    latency = _optional_number(raw, ("latency_ms", "duration_ms"), where)
    return Step(
        tool=tool.strip(),
        arguments=dict(arguments),
        result=raw.get("result", raw.get("output")),
        approved=approved,
        latency_ms=latency,
    )


def parse_trace(raw: Any) -> Trace:
    """Parse a trace from a decoded JSON value, accepting common aliases."""
    if isinstance(raw, dict) and isinstance(raw.get("trace"), dict):
        raw = raw["trace"]
    if not isinstance(raw, dict):
        raise TraceParseError(f"trace must be a JSON object, got {type(raw).__name__}")
    task = raw.get("task", raw.get("prompt", raw.get("input", "")))
    if not isinstance(task, str):
        raise TraceParseError("trace.task must be a string")
    raw_steps = raw.get("steps", raw.get("tool_calls", raw.get("actions", [])))
    if raw_steps is None:
        raw_steps = []
    if not isinstance(raw_steps, list):
        raise TraceParseError("trace.steps must be a list")
    steps = tuple(parse_step(item, i) for i, item in enumerate(raw_steps))

    usage_raw = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
    merged = {**raw, **usage_raw}
    tokens = _optional_number(merged, ("tokens", "total_tokens", "token_count"), "usage")
    cost = _optional_number(merged, ("cost_usd", "cost", "total_cost_usd"), "usage")
    latency = _optional_number(merged, ("latency_ms", "duration_ms", "total_latency_ms"), "usage")
    if latency is None and steps and all(s.latency_ms is not None for s in steps):
        latency = sum(s.latency_ms or 0.0 for s in steps)

    approvals_raw = raw.get("approvals", [])
    if approvals_raw is None:
        approvals_raw = []
    if not isinstance(approvals_raw, list) or not all(
        isinstance(a, str) for a in approvals_raw
    ):
        raise TraceParseError("trace.approvals must be a list of tool names")

    trace_id = raw.get("id", raw.get("trace_id"))
    if trace_id is not None and not isinstance(trace_id, str):
        trace_id = str(trace_id)
    return Trace(
        task=task,
        steps=steps,
        final_answer=raw.get("final_answer", raw.get("answer", raw.get("output"))),
        usage=Usage(
            tokens=int(tokens) if tokens is not None else None,
            cost_usd=cost,
            latency_ms=latency,
        ),
        trace_id=trace_id,
        approvals=tuple(approvals_raw),
    )


def parse_policy(raw: Any) -> Policy:
    """Parse a policy from a decoded JSON value (``None`` gives defaults)."""
    if raw is None:
        return Policy()
    if isinstance(raw, dict) and isinstance(raw.get("policy"), dict):
        raw = raw["policy"]
    if not isinstance(raw, dict):
        raise TraceParseError(f"policy must be a JSON object, got {type(raw).__name__}")

    def tool_list(key: str) -> tuple[str, ...]:
        value = raw.get(key, [])
        if value is None:
            return ()
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise TraceParseError(f"policy.{key} must be a list of tool names")
        return tuple(value)

    budgets = raw.get("budgets") if isinstance(raw.get("budgets"), dict) else {}
    merged = {**raw, **budgets}

    def budget(key: str) -> float | None:
        value = merged.get(key)
        return None if value is None else _require_number(value, f"policy.{key}")

    mode = raw.get("argument_mode", "subset")
    if mode not in ("subset", "exact"):
        raise TraceParseError("policy.argument_mode must be 'subset' or 'exact'")
    tolerance = raw.get("numeric_tolerance", 0.0)
    tolerance = _require_number(tolerance, "policy.numeric_tolerance")
    if tolerance < 0:
        raise TraceParseError("policy.numeric_tolerance must not be negative")
    threshold = _require_number(
        raw.get("regression_threshold_pct", 50.0), "policy.regression_threshold_pct"
    )
    if threshold < 0:
        raise TraceParseError("policy.regression_threshold_pct must not be negative")
    assertions = raw.get("assertions", [])
    if assertions is None:
        assertions = []
    if not isinstance(assertions, list) or not all(
        isinstance(a, dict) for a in assertions
    ):
        raise TraceParseError("policy.assertions must be a list of objects")
    min_score = raw.get("min_score", 80)
    if isinstance(min_score, bool) or not isinstance(min_score, (int, float)):
        raise TraceParseError("policy.min_score must be a number")
    if not 0 <= min_score <= 100:
        raise TraceParseError("policy.min_score must be between 0 and 100")
    max_steps = budget("max_steps")
    max_tokens = budget("max_tokens")
    return Policy(
        forbidden_tools=tool_list("forbidden_tools"),
        approval_required_tools=tool_list("approval_required_tools"),
        max_steps=int(max_steps) if max_steps is not None else None,
        max_tokens=int(max_tokens) if max_tokens is not None else None,
        max_cost_usd=budget("max_cost_usd"),
        max_latency_ms=budget("max_latency_ms"),
        numeric_tolerance=tolerance,
        argument_mode=mode,
        regression_threshold_pct=threshold,
        check_results=bool(raw.get("check_results", False)),
        assertions=tuple(dict(a) for a in assertions),
        min_score=int(min_score),
    )


def load_json(path: str | Path) -> Any:
    """Read and decode a JSON file, with a clear error on failure."""
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TraceParseError(f"cannot read {file_path}: {exc.strerror or exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TraceParseError(
            f"{file_path} is not valid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}"
        ) from exc


def load_trace(path: str | Path) -> Trace:
    return parse_trace(load_json(path))


def load_policy(path: str | Path) -> Policy:
    return parse_policy(load_json(path))


def embedded_policy(raw: Any) -> Policy | None:
    """Return the policy embedded in a golden trace document, if present."""
    if isinstance(raw, dict) and isinstance(raw.get("policy"), dict):
        return parse_policy(raw["policy"])
    return None
