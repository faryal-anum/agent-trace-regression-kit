"""Run the bundled refund-agent example end to end.

Usage:  python3 examples/demo.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agent_trace_regression import (  # noqa: E402
    analyse_flakiness,
    compare_traces,
    load_trace,
    render_flakiness_text,
    render_text,
)
from agent_trace_regression.models import embedded_policy, load_json  # noqa: E402

EXAMPLES = Path(__file__).resolve().parent


def main() -> int:
    golden_raw = load_json(EXAMPLES / "golden-trace.json")
    from agent_trace_regression import parse_trace

    golden = parse_trace(golden_raw)
    policy = embedded_policy(golden_raw)

    print("Healthy candidate run")
    print("=====================")
    print(render_text(compare_traces(
        golden, load_trace(EXAMPLES / "candidate-passing.json"), policy
    )))
    print()
    print("Regressed candidate run")
    print("=======================")
    print(render_text(compare_traces(
        golden, load_trace(EXAMPLES / "candidate-regressed.json"), policy
    )))
    print()
    print("Flakiness across repeated runs")
    print("==============================")
    runs = [load_trace(EXAMPLES / f"run-{i}.json") for i in (1, 2, 3)]
    runs.append(load_trace(EXAMPLES / "candidate-regressed.json"))
    print(render_flakiness_text(analyse_flakiness(golden, runs, policy)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
