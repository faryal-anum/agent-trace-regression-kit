import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agent_trace_regression import (
    compare_traces,
    load_trace,
    parse_trace,
    render_html,
    render_json,
    render_text,
)
from agent_trace_regression.cli import DEMO_GOLDEN, DEMO_PASSING, DEMO_REGRESSED, main
from agent_trace_regression.models import TraceParseError, load_json

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def run_cli(argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class ExampleFileTests(unittest.TestCase):
    def test_examples_load(self):
        golden = load_trace(EXAMPLES / "golden-trace.json")
        self.assertEqual(len(golden.steps), 4)
        self.assertEqual(golden.tool_sequence[2], "issue_refund")

    def test_passing_example_passes_gate(self):
        code, out, _ = run_cli([
            "gate",
            str(EXAMPLES / "golden-trace.json"),
            str(EXAMPLES / "candidate-passing.json"),
        ])
        self.assertEqual(code, 0)
        self.assertIn("PASS", out)

    def test_regressed_example_fails_gate(self):
        code, out, _ = run_cli([
            "gate",
            str(EXAMPLES / "golden-trace.json"),
            str(EXAMPLES / "candidate-regressed.json"),
        ])
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.assertIn("FORBIDDEN_TOOL", out)
        self.assertIn("APPROVAL_MISSING", out)

    def test_compare_always_exits_zero(self):
        code, _, _ = run_cli([
            "compare",
            str(EXAMPLES / "golden-trace.json"),
            str(EXAMPLES / "candidate-regressed.json"),
        ])
        self.assertEqual(code, 0)


class CliTests(unittest.TestCase):
    def test_demo_runs(self):
        code, out, _ = run_cli(["demo"])
        self.assertEqual(code, 0)
        self.assertIn("healthy candidate", out)
        self.assertIn("regressed candidate", out)
        self.assertIn("flakiness", out)

    def test_missing_file_exits_two(self):
        code, _, err = run_cli(["gate", "nope.json", "also-nope.json"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_invalid_json_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            code, _, err = run_cli(["compare", str(bad), str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_json_and_html_reports_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "report.json"
            html_path = Path(tmp) / "report.html"
            code, _, _ = run_cli([
                "compare",
                str(EXAMPLES / "golden-trace.json"),
                str(EXAMPLES / "candidate-passing.json"),
                "--json", str(json_path),
                "--html", str(html_path),
            ])
            self.assertEqual(code, 0)
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertTrue(data["passed"])
            self.assertIn("<!DOCTYPE html>", html_path.read_text(encoding="utf-8"))

    def test_min_score_override(self):
        code, _, _ = run_cli([
            "gate",
            str(EXAMPLES / "golden-trace.json"),
            str(EXAMPLES / "candidate-passing.json"),
            "--min-score", "101",
        ])
        # Score is 100, so a minimum of 101 can never pass.
        self.assertEqual(code, 1)

    def test_separate_policy_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy_path = Path(tmp) / "policy.json"
            policy_path.write_text(
                json.dumps({"forbidden_tools": ["send_receipt"]}),
                encoding="utf-8",
            )
            code, out, _ = run_cli([
                "gate",
                str(EXAMPLES / "golden-trace.json"),
                str(EXAMPLES / "candidate-passing.json"),
                "--policy", str(policy_path),
            ])
        self.assertEqual(code, 1)
        self.assertIn("FORBIDDEN_TOOL", out)

    def test_flakiness_command(self):
        code, out, _ = run_cli([
            "flakiness",
            str(EXAMPLES / "golden-trace.json"),
            str(EXAMPLES / "run-1.json"),
            str(EXAMPLES / "run-2.json"),
            str(EXAMPLES / "candidate-regressed.json"),
            "--min-pass-rate", "0.5",
        ])
        self.assertEqual(code, 0)
        self.assertIn("flakiness report", out)

    def test_flakiness_below_pass_rate_exits_one(self):
        code, _, _ = run_cli([
            "flakiness",
            str(EXAMPLES / "golden-trace.json"),
            str(EXAMPLES / "candidate-regressed.json"),
        ])
        self.assertEqual(code, 1)


class ReportTests(unittest.TestCase):
    def setUp(self):
        from agent_trace_regression import parse_policy

        self.golden = parse_trace(DEMO_GOLDEN)
        self.policy = parse_policy(DEMO_GOLDEN["policy"])
        self.passing = compare_traces(
            self.golden, parse_trace(DEMO_PASSING), self.policy
        )
        self.regressed = compare_traces(
            self.golden, parse_trace(DEMO_REGRESSED), self.policy
        )

    def test_text_report_passing(self):
        text = render_text(self.passing)
        self.assertIn("100/100", text)
        self.assertIn("PASS", text)
        self.assertIn("No findings", text)

    def test_text_report_regressed_lists_findings(self):
        text = render_text(self.regressed)
        self.assertIn("FAIL", text)
        self.assertIn("TOOL_MISSING", text)
        self.assertIn("export_customer_data", text)

    def test_json_report_is_valid(self):
        data = json.loads(render_json(self.regressed))
        self.assertFalse(data["passed"])
        self.assertGreater(data["counts"]["errors"], 0)

    def test_html_report_self_contained(self):
        page = render_html(self.regressed)
        self.assertIn("<style>", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)
        self.assertIn("Release gate: FAIL", page)

    def test_html_escapes_task_text(self):
        evil = parse_trace({**DEMO_GOLDEN, "task": "<script>alert(1)</script>"})
        page = render_html(compare_traces(evil, parse_trace(DEMO_PASSING), self.policy))
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_load_json_missing_file(self):
        with self.assertRaises(TraceParseError):
            load_json(EXAMPLES / "does-not-exist.json")


if __name__ == "__main__":
    unittest.main()
