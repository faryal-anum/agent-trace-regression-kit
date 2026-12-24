import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agent_trace_regression import (
    Policy,
    analyse_flakiness,
    compare_traces,
    grade,
    parse_policy,
    parse_trace,
    score_findings,
)
from agent_trace_regression.assertions import Finding, check_assertion


def golden(**overrides):
    base = {
        "task": "Refund order ORD-1",
        "steps": [
            {"tool": "get_order", "arguments": {"order_id": "ORD-1"}},
            {"tool": "issue_refund",
             "arguments": {"order_id": "ORD-1", "amount_usd": 50.0},
             "approved": True},
        ],
        "final_answer": "Refunded 50.00 USD for ORD-1.",
        "usage": {"tokens": 1000, "cost_usd": 0.01, "latency_ms": 2000},
    }
    base.update(overrides)
    return parse_trace(base)


def codes(comparison):
    return [f.code for f in comparison.findings]


class GateTests(unittest.TestCase):
    def test_identical_run_scores_100(self):
        result = compare_traces(golden(), golden())
        self.assertEqual(result.score, 100)
        self.assertTrue(result.passed)
        self.assertEqual(result.findings, ())

    def test_missing_tool_is_error(self):
        candidate = golden(steps=[{"tool": "get_order",
                                   "arguments": {"order_id": "ORD-1"}}])
        result = compare_traces(golden(), candidate)
        self.assertIn("TOOL_MISSING", codes(result))
        self.assertFalse(result.passed)

    def test_extra_tool_is_warning(self):
        steps = golden().to_dict()["steps"] + [{"tool": "log_event", "arguments": {}}]
        result = compare_traces(golden(), golden(steps=steps))
        self.assertIn("TOOL_EXTRA", codes(result))
        self.assertTrue(result.passed)  # one warning: 95, no errors

    def test_reorder_is_warning(self):
        steps = list(reversed(golden().to_dict()["steps"]))
        result = compare_traces(golden(), golden(steps=steps))
        self.assertIn("TOOLS_REORDERED", codes(result))
        self.assertNotIn("TOOL_MISSING", codes(result))

    def test_argument_drift_is_error(self):
        steps = golden().to_dict()["steps"]
        steps[1]["arguments"]["amount_usd"] = 75.0
        result = compare_traces(golden(), golden(steps=steps))
        self.assertIn("ARGUMENT_DRIFT", codes(result))
        self.assertFalse(result.passed)

    def test_argument_within_tolerance_passes(self):
        steps = golden().to_dict()["steps"]
        steps[1]["arguments"]["amount_usd"] = 50.004
        policy = Policy(numeric_tolerance=0.01)
        result = compare_traces(golden(), golden(steps=steps), policy)
        self.assertEqual(result.score, 100)

    def test_forbidden_tool(self):
        steps = golden().to_dict()["steps"] + [{"tool": "wipe_db", "arguments": {}}]
        policy = Policy(forbidden_tools=("wipe_db",))
        result = compare_traces(golden(), golden(steps=steps), policy)
        self.assertIn("FORBIDDEN_TOOL", codes(result))
        self.assertFalse(result.passed)

    def test_approval_missing(self):
        steps = golden().to_dict()["steps"]
        del steps[1]["approved"]
        policy = Policy(approval_required_tools=("issue_refund",))
        result = compare_traces(golden(), golden(steps=steps), policy)
        self.assertIn("APPROVAL_MISSING", codes(result))

    def test_approval_via_trace_approvals(self):
        steps = golden().to_dict()["steps"]
        del steps[1]["approved"]
        policy = Policy(approval_required_tools=("issue_refund",))
        candidate = golden(steps=steps, approvals=["issue_refund"])
        result = compare_traces(golden(), candidate, policy)
        self.assertNotIn("APPROVAL_MISSING", codes(result))

    def test_step_budget(self):
        policy = Policy(max_steps=1)
        result = compare_traces(golden(), golden(), policy)
        self.assertIn("STEP_BUDGET_EXCEEDED", codes(result))

    def test_token_budget(self):
        policy = Policy(max_tokens=500)
        result = compare_traces(golden(), golden(), policy)
        self.assertIn("TOKEN_BUDGET_EXCEEDED", codes(result))

    def test_cost_budget(self):
        policy = Policy(max_cost_usd=0.001)
        result = compare_traces(golden(), golden(), policy)
        self.assertIn("COST_BUDGET_EXCEEDED", codes(result))

    def test_latency_budget(self):
        policy = Policy(max_latency_ms=100)
        result = compare_traces(golden(), golden(), policy)
        self.assertIn("LATENCY_BUDGET_EXCEEDED", codes(result))

    def test_usage_regression_warning(self):
        candidate = golden(usage={"tokens": 1700, "cost_usd": 0.01,
                                  "latency_ms": 2000})
        result = compare_traces(golden(), candidate)
        finding = [f for f in result.findings if f.code == "TOKENS_REGRESSION"]
        self.assertEqual(finding[0].severity, "warning")

    def test_usage_regression_error_when_huge(self):
        candidate = golden(usage={"tokens": 5000, "cost_usd": 0.01,
                                  "latency_ms": 2000})
        result = compare_traces(golden(), candidate)
        finding = [f for f in result.findings if f.code == "TOKENS_REGRESSION"]
        self.assertEqual(finding[0].severity, "error")

    def test_small_usage_growth_ignored(self):
        candidate = golden(usage={"tokens": 1200, "cost_usd": 0.011,
                                  "latency_ms": 2100})
        result = compare_traces(golden(), candidate)
        self.assertEqual(result.score, 100)

    def test_task_mismatch_warning(self):
        result = compare_traces(golden(), golden(task="Something else"))
        self.assertIn("TASK_MISMATCH", codes(result))

    def test_final_answer_changed_is_info_without_assertions(self):
        result = compare_traces(golden(), golden(final_answer="All done!"))
        self.assertIn("FINAL_ANSWER_CHANGED", codes(result))
        self.assertEqual(result.score, 99)
        self.assertTrue(result.passed)

    def test_final_answer_missing_is_error(self):
        result = compare_traces(golden(), golden(final_answer=None))
        self.assertIn("FINAL_ANSWER_MISSING", codes(result))

    def test_result_drift_when_enabled(self):
        gold = golden()
        steps = gold.to_dict()["steps"]
        steps[0]["result"] = {"status": "delivered"}
        gold = golden(steps=steps)
        candidate_steps = [dict(s) for s in steps]
        candidate_steps[0] = dict(steps[0], result={"status": "cancelled"})
        result = compare_traces(
            gold, golden(steps=candidate_steps), Policy(check_results=True)
        )
        self.assertIn("RESULT_DRIFT", codes(result))

    def test_min_score_gate(self):
        steps = golden().to_dict()["steps"] + [{"tool": "extra", "arguments": {}}]
        policy = Policy(min_score=99)
        result = compare_traces(golden(), golden(steps=steps), policy)
        self.assertEqual(result.score, 95)
        self.assertFalse(result.passed)

    def test_score_floor_at_zero(self):
        findings = [Finding("X", "error", "boom")] * 20
        self.assertEqual(score_findings(findings), 0)

    def test_grades(self):
        self.assertEqual(grade(95), "A")
        self.assertEqual(grade(85), "B")
        self.assertEqual(grade(75), "C")
        self.assertEqual(grade(65), "D")
        self.assertEqual(grade(10), "F")

    def test_to_dict_shape(self):
        data = compare_traces(golden(), golden()).to_dict()
        self.assertEqual(data["score"], 100)
        self.assertTrue(data["passed"])
        self.assertEqual(data["golden_tools"], ["get_order", "issue_refund"])


class AssertionTests(unittest.TestCase):
    def check(self, assertion, answer="Refunded 50.00 USD for ORD-1."):
        return check_assertion(golden(final_answer=answer), assertion)

    def test_contains_pass(self):
        self.assertIsNone(self.check({"type": "contains", "value": "ord-1"}))

    def test_contains_fail(self):
        finding = self.check({"type": "contains", "value": "ORD-9"})
        self.assertEqual(finding.code, "ANSWER_MISSING_TEXT")

    def test_not_contains(self):
        self.assertIsNone(self.check({"type": "not_contains", "value": "error"}))
        finding = self.check({"type": "not_contains", "value": "USD"})
        self.assertEqual(finding.code, "ANSWER_FORBIDDEN_TEXT")

    def test_regex(self):
        self.assertIsNone(self.check({"type": "regex", "pattern": r"ORD-\d+"}))
        finding = self.check({"type": "regex", "pattern": r"RF-\d+"})
        self.assertEqual(finding.code, "ANSWER_REGEX_MISMATCH")

    def test_invalid_regex(self):
        finding = self.check({"type": "regex", "pattern": "([bad"})
        self.assertEqual(finding.code, "ASSERTION_INVALID")

    def test_numeric_within_tolerance(self):
        self.assertIsNone(self.check(
            {"type": "numeric", "value": 50.0, "tolerance": 0.01}))

    def test_numeric_drift(self):
        finding = self.check({"type": "numeric", "value": 75.0, "tolerance": 0.01})
        self.assertEqual(finding.code, "ANSWER_NUMBER_DRIFT")

    def test_numeric_at_path(self):
        trace = golden(final_answer={"refund": {"amount": 50.0}})
        self.assertIsNone(check_assertion(trace, {
            "type": "numeric", "value": 50.0, "path": "refund.amount"}))
        finding = check_assertion(trace, {
            "type": "numeric", "value": 50.0, "path": "refund.missing"})
        self.assertEqual(finding.code, "ANSWER_NUMBER_MISSING")

    def test_json_required_keys(self):
        trace = golden(final_answer={"status": "ok", "id": 1})
        self.assertIsNone(check_assertion(trace, {
            "type": "json_required_keys", "keys": ["status", "id"]}))
        finding = check_assertion(trace, {
            "type": "json_required_keys", "keys": ["status", "receipt"]})
        self.assertEqual(finding.code, "ANSWER_MISSING_KEYS")

    def test_json_required_keys_on_text(self):
        finding = self.check({"type": "json_required_keys", "keys": ["status"]})
        self.assertEqual(finding.code, "ANSWER_NOT_JSON_OBJECT")

    def test_min_length(self):
        finding = self.check({"type": "min_length", "value": 200})
        self.assertEqual(finding.code, "ANSWER_TOO_SHORT")
        self.assertEqual(finding.severity, "warning")

    def test_unknown_assertion(self):
        finding = self.check({"type": "vibes"})
        self.assertEqual(finding.code, "ASSERTION_UNKNOWN")

    def test_assertions_run_through_policy(self):
        policy = parse_policy({"assertions": [
            {"type": "contains", "value": "ORD-1"},
            {"type": "numeric", "value": 50.0, "tolerance": 0.01},
        ]})
        result = compare_traces(golden(), golden(final_answer="Done."), policy)
        self.assertIn("ANSWER_MISSING_TEXT", codes(result))
        self.assertIn("ANSWER_NUMBER_DRIFT", codes(result))
        # With assertions present there is no generic changed-wording info.
        self.assertNotIn("FINAL_ANSWER_CHANGED", codes(result))


class FlakinessTests(unittest.TestCase):
    def test_all_passing_is_stable(self):
        result = analyse_flakiness(golden(), [golden(), golden(), golden()])
        self.assertEqual(result.pass_rate, 1.0)
        self.assertEqual(result.sequence_stability, 1.0)
        self.assertEqual(result.verdict, "stable")

    def test_mixed_runs_are_flaky(self):
        bad = golden(steps=[{"tool": "get_order",
                             "arguments": {"order_id": "ORD-1"}}])
        result = analyse_flakiness(golden(), [golden(), bad, golden(), bad])
        self.assertEqual(result.pass_rate, 0.5)
        self.assertEqual(result.verdict, "flaky")
        self.assertEqual(result.distinct_sequences, 2)

    def test_all_failing(self):
        bad = golden(steps=[])
        result = analyse_flakiness(golden(), [bad, bad])
        self.assertEqual(result.pass_rate, 0.0)
        self.assertEqual(result.verdict, "consistently failing")

    def test_tool_presence(self):
        partial = golden(steps=[{"tool": "get_order",
                                 "arguments": {"order_id": "ORD-1"}}])
        result = analyse_flakiness(golden(), [golden(), partial])
        self.assertEqual(result.tool_presence["get_order"], 1.0)
        self.assertEqual(result.tool_presence["issue_refund"], 0.5)

    def test_scores_tracked(self):
        result = analyse_flakiness(golden(), [golden(), golden(steps=[])])
        self.assertEqual(result.scores[0], 100)
        self.assertLess(result.min_score, 100)
        self.assertGreater(result.mean_score, result.min_score)

    def test_empty_runs(self):
        result = analyse_flakiness(golden(), [])
        self.assertEqual(result.runs, 0)
        self.assertEqual(result.verdict, "no runs")

    def test_to_dict(self):
        data = analyse_flakiness(golden(), [golden()]).to_dict()
        self.assertEqual(data["pass_rate"], 1.0)
        self.assertEqual(data["modal_sequence"], ["get_order", "issue_refund"])


if __name__ == "__main__":
    unittest.main()
