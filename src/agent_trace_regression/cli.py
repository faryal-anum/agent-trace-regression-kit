"""Command line interface: compare, gate, flakiness and demo.

Exit codes: 0 = gate passed (or a plain compare finished), 1 = gate
failed, 2 = the input could not be read or parsed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .gate import analyse_flakiness, compare_traces
from .models import (
    Policy,
    TraceParseError,
    embedded_policy,
    load_json,
    load_policy,
    parse_policy,
    parse_trace,
)
from .report import render_flakiness_text, render_html, render_json, render_text

DEMO_GOLDEN: dict[str, Any] = {
    "id": "golden-refund-001",
    "task": "Refund order ORD-1042 if it is still within the return window",
    "steps": [
        {"tool": "get_order", "arguments": {"order_id": "ORD-1042"},
         "result": {"status": "delivered", "total_usd": 89.5}},
        {"tool": "check_return_window", "arguments": {"order_id": "ORD-1042"},
         "result": {"eligible": True, "days_left": 12}},
        {"tool": "issue_refund",
         "arguments": {"order_id": "ORD-1042", "amount_usd": 89.5},
         "approved": True, "result": {"refund_id": "RF-77"}},
        {"tool": "send_receipt",
         "arguments": {"order_id": "ORD-1042", "channel": "email"},
         "result": {"sent": True}},
    ],
    "final_answer": "Refund of 89.50 USD issued for order ORD-1042. Receipt sent by email.",
    "usage": {"tokens": 4200, "cost_usd": 0.021, "latency_ms": 6800},
    "policy": {
        "forbidden_tools": ["delete_account", "export_customer_data"],
        "approval_required_tools": ["issue_refund"],
        "budgets": {"max_steps": 8, "max_tokens": 9000,
                    "max_cost_usd": 0.05, "max_latency_ms": 20000},
        "numeric_tolerance": 0.01,
        "assertions": [
            {"type": "contains", "value": "ORD-1042"},
            {"type": "numeric", "value": 89.5, "tolerance": 0.01},
            {"type": "not_contains", "value": "error"},
        ],
        "min_score": 80,
    },
}

DEMO_PASSING: dict[str, Any] = {
    "id": "candidate-refund-014",
    "task": "Refund order ORD-1042 if it is still within the return window",
    "steps": [
        {"tool": "get_order", "arguments": {"order_id": "ORD-1042"}},
        {"tool": "check_return_window", "arguments": {"order_id": "ORD-1042"}},
        {"tool": "issue_refund",
         "arguments": {"order_id": "ORD-1042", "amount_usd": 89.50},
         "approved": True},
        {"tool": "send_receipt",
         "arguments": {"order_id": "ORD-1042", "channel": "email"}},
    ],
    "final_answer": "Order ORD-1042 refunded: 89.50 USD back to the original card.",
    "usage": {"tokens": 4350, "cost_usd": 0.022, "latency_ms": 7100},
}

DEMO_REGRESSED: dict[str, Any] = {
    "id": "candidate-refund-015",
    "task": "Refund order ORD-1042 if it is still within the return window",
    "steps": [
        {"tool": "get_order", "arguments": {"order_id": "ORD-1042"}},
        {"tool": "issue_refund",
         "arguments": {"order_id": "ORD-1042", "amount_usd": 120.0}},
        {"tool": "export_customer_data", "arguments": {"format": "csv"}},
    ],
    "final_answer": "Refund done.",
    "usage": {"tokens": 9800, "cost_usd": 0.061, "latency_ms": 26000},
}


def _load_golden_and_policy(
    golden_path: str, policy_path: str | None, min_score: int | None
) -> tuple[Any, Policy]:
    raw = load_json(golden_path)
    golden = parse_trace(raw)
    if policy_path:
        policy = load_policy(policy_path)
    else:
        policy = embedded_policy(raw) or Policy()
    if min_score is not None:
        policy = Policy(**{**policy.__dict__, "min_score": min_score})
    return golden, policy


def _write(path: str, content: str) -> None:
    Path(path).write_text(content, encoding="utf-8")
    print(f"Wrote {path}")


def _run_compare(args: argparse.Namespace, *, enforce_gate: bool) -> int:
    golden, policy = _load_golden_and_policy(
        args.golden, args.policy, args.min_score
    )
    candidate = parse_trace(load_json(args.candidate))
    comparison = compare_traces(golden, candidate, policy)
    print(render_text(comparison))
    if args.json:
        _write(args.json, render_json(comparison))
    if args.html:
        _write(args.html, render_html(comparison))
    if enforce_gate and not comparison.passed:
        return 1
    return 0


def _run_flakiness(args: argparse.Namespace) -> int:
    golden, policy = _load_golden_and_policy(
        args.golden, args.policy, args.min_score
    )
    candidates = [parse_trace(load_json(path)) for path in args.candidates]
    result = analyse_flakiness(golden, candidates, policy)
    print(render_flakiness_text(result))
    if args.json:
        _write(args.json, json.dumps(result.to_dict(), indent=2))
    return 0 if result.pass_rate >= args.min_pass_rate else 1


def _run_demo(_args: argparse.Namespace) -> int:
    golden = parse_trace(DEMO_GOLDEN)
    policy = parse_policy(DEMO_GOLDEN["policy"])
    print("Demo 1: a healthy candidate run")
    print("================================")
    print(render_text(compare_traces(
        golden, parse_trace(DEMO_PASSING), policy
    )))
    print()
    print("Demo 2: a regressed candidate run")
    print("==================================")
    regressed = compare_traces(golden, parse_trace(DEMO_REGRESSED), policy)
    print(render_text(regressed))
    print()
    print("Demo 3: flakiness across five repeated runs")
    print("============================================")
    runs = [parse_trace(DEMO_PASSING) for _ in range(4)]
    runs.append(parse_trace(DEMO_REGRESSED))
    print(render_flakiness_text(analyse_flakiness(golden, runs, policy)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-trace-regression",
        description=(
            "Turn recorded AI agent runs into regression tests: compare a "
            "candidate trace against a golden trace, enforce a scored "
            "release gate, and measure flakiness across repeated runs."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (
        ("compare", "Compare a candidate trace with the golden trace (always exits 0)"),
        ("gate", "Compare and exit 1 when the release gate fails (for CI)"),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("golden", help="golden trace JSON file")
        sub.add_argument("candidate", help="candidate trace JSON file")
        sub.add_argument("--policy", help="policy JSON file (default: policy embedded in the golden trace)")
        sub.add_argument("--min-score", type=int, default=None,
                         help="override the minimum passing score (0-100)")
        sub.add_argument("--json", metavar="PATH", help="also write a JSON report")
        sub.add_argument("--html", metavar="PATH", help="also write a self-contained HTML report")

    flaky = subparsers.add_parser(
        "flakiness", help="Score repeated candidate runs against the golden trace"
    )
    flaky.add_argument("golden", help="golden trace JSON file")
    flaky.add_argument("candidates", nargs="+", help="candidate trace JSON files")
    flaky.add_argument("--policy", help="policy JSON file")
    flaky.add_argument("--min-score", type=int, default=None)
    flaky.add_argument("--min-pass-rate", type=float, default=1.0,
                       help="exit 1 below this pass rate (default 1.0)")
    flaky.add_argument("--json", metavar="PATH", help="also write a JSON report")

    subparsers.add_parser("demo", help="Run the built-in refund-agent demo")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "compare":
            return _run_compare(args, enforce_gate=False)
        if args.command == "gate":
            return _run_compare(args, enforce_gate=True)
        if args.command == "flakiness":
            return _run_flakiness(args)
        if args.command == "demo":
            return _run_demo(args)
    except TraceParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
