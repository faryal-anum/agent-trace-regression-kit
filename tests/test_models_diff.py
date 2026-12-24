import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agent_trace_regression.diff import compare_values, diff_sequences
from agent_trace_regression.models import (
    Policy,
    Step,
    TraceParseError,
    embedded_policy,
    parse_policy,
    parse_trace,
)


def trace_dict(**overrides):
    base = {
        "task": "Do the thing",
        "steps": [{"tool": "search", "arguments": {"q": "x"}}],
        "final_answer": "done",
        "usage": {"tokens": 100, "cost_usd": 0.01, "latency_ms": 500},
    }
    base.update(overrides)
    return base


class ParseTraceTests(unittest.TestCase):
    def test_basic_parse(self):
        trace = parse_trace(trace_dict(id="t1"))
        self.assertEqual(trace.task, "Do the thing")
        self.assertEqual(trace.tool_sequence, ["search"])
        self.assertEqual(trace.usage.tokens, 100)
        self.assertEqual(trace.trace_id, "t1")

    def test_aliases(self):
        trace = parse_trace({
            "prompt": "hi",
            "tool_calls": [{"name": "lookup", "args": {"id": 1}, "output": "ok"}],
            "answer": "yes",
            "total_tokens": 42,
        })
        self.assertEqual(trace.task, "hi")
        self.assertEqual(trace.steps[0].tool, "lookup")
        self.assertEqual(trace.steps[0].arguments, {"id": 1})
        self.assertEqual(trace.steps[0].result, "ok")
        self.assertEqual(trace.final_answer, "yes")
        self.assertEqual(trace.usage.tokens, 42)

    def test_wrapped_trace(self):
        trace = parse_trace({"trace": trace_dict()})
        self.assertEqual(trace.step_count, 1)

    def test_empty_steps_allowed(self):
        trace = parse_trace(trace_dict(steps=[]))
        self.assertEqual(trace.tool_sequence, [])

    def test_latency_summed_from_steps(self):
        trace = parse_trace(trace_dict(
            usage={},
            steps=[
                {"tool": "a", "latency_ms": 100},
                {"tool": "b", "latency_ms": 250},
            ],
        ))
        self.assertEqual(trace.usage.latency_ms, 350)

    def test_non_object_rejected(self):
        with self.assertRaises(TraceParseError):
            parse_trace([1, 2])

    def test_step_must_be_object(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(steps=["search"]))

    def test_step_needs_tool_name(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(steps=[{"arguments": {}}]))

    def test_arguments_must_be_object(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(steps=[{"tool": "a", "arguments": [1]}]))

    def test_approved_must_be_bool(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(steps=[{"tool": "a", "approved": "yes"}]))

    def test_usage_must_be_numeric(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(usage={"tokens": "many"}))

    def test_bool_is_not_a_number(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(usage={"tokens": True}))

    def test_approvals_list(self):
        trace = parse_trace(trace_dict(approvals=["issue_refund"]))
        self.assertEqual(trace.approvals, ("issue_refund",))

    def test_approvals_must_be_strings(self):
        with self.assertRaises(TraceParseError):
            parse_trace(trace_dict(approvals=[3]))

    def test_to_dict_round_trip(self):
        trace = parse_trace(trace_dict(id="x", approvals=["a"]))
        again = parse_trace(trace.to_dict())
        self.assertEqual(again.tool_sequence, trace.tool_sequence)
        self.assertEqual(again.usage.tokens, 100)
        self.assertEqual(again.approvals, ("a",))

    def test_final_answer_text_for_object(self):
        trace = parse_trace(trace_dict(final_answer={"b": 1, "a": 2}))
        self.assertIn('"a": 2', trace.final_answer_text())


class ParsePolicyTests(unittest.TestCase):
    def test_defaults(self):
        policy = parse_policy(None)
        self.assertEqual(policy.min_score, 80)
        self.assertEqual(policy.argument_mode, "subset")

    def test_full_policy(self):
        policy = parse_policy({
            "forbidden_tools": ["wipe"],
            "approval_required_tools": ["pay"],
            "budgets": {"max_steps": 5, "max_cost_usd": 0.1},
            "numeric_tolerance": 0.5,
            "argument_mode": "exact",
            "assertions": [{"type": "contains", "value": "ok"}],
            "min_score": 90,
        })
        self.assertEqual(policy.forbidden_tools, ("wipe",))
        self.assertEqual(policy.max_steps, 5)
        self.assertEqual(policy.max_cost_usd, 0.1)
        self.assertEqual(policy.argument_mode, "exact")

    def test_bad_mode_rejected(self):
        with self.assertRaises(TraceParseError):
            parse_policy({"argument_mode": "fuzzy"})

    def test_negative_tolerance_rejected(self):
        with self.assertRaises(TraceParseError):
            parse_policy({"numeric_tolerance": -1})

    def test_min_score_range(self):
        with self.assertRaises(TraceParseError):
            parse_policy({"min_score": 101})

    def test_tool_list_must_be_strings(self):
        with self.assertRaises(TraceParseError):
            parse_policy({"forbidden_tools": [1]})

    def test_embedded_policy(self):
        raw = trace_dict(policy={"min_score": 70})
        self.assertEqual(embedded_policy(raw).min_score, 70)
        self.assertIsNone(embedded_policy(trace_dict()))

    def test_policy_to_dict_round_trip(self):
        policy = Policy(forbidden_tools=("x",), max_steps=3, min_score=75)
        again = parse_policy(policy.to_dict())
        self.assertEqual(again.forbidden_tools, ("x",))
        self.assertEqual(again.max_steps, 3)
        self.assertEqual(again.min_score, 75)


class SequenceDiffTests(unittest.TestCase):
    def test_identical(self):
        diff = diff_sequences(["a", "b"], ["a", "b"])
        self.assertTrue(diff.identical)
        self.assertEqual(diff.similarity, 1.0)

    def test_missing_step(self):
        diff = diff_sequences(["a", "b", "c"], ["a", "c"])
        self.assertEqual(diff.missing, (1,))
        self.assertEqual(diff.extra, ())
        self.assertFalse(diff.reordered)

    def test_extra_step(self):
        diff = diff_sequences(["a", "c"], ["a", "b", "c"])
        self.assertEqual(diff.extra, (1,))
        self.assertEqual(diff.missing, ())

    def test_reorder_detected(self):
        diff = diff_sequences(["a", "b", "c"], ["b", "a", "c"])
        self.assertTrue(diff.reordered)
        self.assertEqual(diff.missing, ())
        self.assertEqual(diff.extra, ())

    def test_reorder_with_duplicates_pairs_by_occurrence(self):
        diff = diff_sequences(["a", "b", "a"], ["a", "a", "b"])
        self.assertTrue(diff.reordered)
        self.assertEqual(len(diff.matched), 3)

    def test_replacement_is_missing_plus_extra(self):
        diff = diff_sequences(["a", "b"], ["a", "z"])
        self.assertEqual(diff.missing, (1,))
        self.assertEqual(diff.extra, (1,))

    def test_empty_sequences(self):
        diff = diff_sequences([], [])
        self.assertTrue(diff.identical)
        self.assertEqual(diff.similarity, 1.0)

    def test_all_missing(self):
        diff = diff_sequences(["a", "b"], [])
        self.assertEqual(diff.missing, (0, 1))
        self.assertEqual(diff.similarity, 0.0)

    def test_similarity_fraction(self):
        diff = diff_sequences(["a", "b", "c", "d"], ["a", "b"])
        self.assertAlmostEqual(diff.similarity, 0.5)

    def test_insertion_does_not_shift_everything(self):
        diff = diff_sequences(
            ["a", "b", "c", "d"], ["a", "x", "b", "c", "d"]
        )
        self.assertEqual(diff.missing, ())
        self.assertEqual(diff.extra, (1,))
        self.assertEqual(len(diff.matched), 4)


class ArgumentDriftTests(unittest.TestCase):
    def test_equal_arguments(self):
        self.assertEqual(compare_values({"a": 1}, {"a": 1}, ""), [])

    def test_changed_value(self):
        drifts = compare_values({"a": 1}, {"a": 2}, "")
        self.assertEqual(len(drifts), 1)
        self.assertEqual(drifts[0].kind, "changed")
        self.assertEqual(drifts[0].path, "a")

    def test_missing_key(self):
        drifts = compare_values({"a": 1, "b": 2}, {"a": 1}, "")
        self.assertEqual(drifts[0].kind, "missing")
        self.assertEqual(drifts[0].path, "b")

    def test_subset_mode_ignores_added_keys(self):
        self.assertEqual(
            compare_values({"a": 1}, {"a": 1, "b": 2}, "", mode="subset"), []
        )

    def test_exact_mode_flags_added_keys(self):
        drifts = compare_values({"a": 1}, {"a": 1, "b": 2}, "", mode="exact")
        self.assertEqual(drifts[0].kind, "added")

    def test_numeric_tolerance(self):
        self.assertEqual(
            compare_values({"p": 89.5}, {"p": 89.504}, "", tolerance=0.01), []
        )
        self.assertEqual(
            len(compare_values({"p": 89.5}, {"p": 89.6}, "", tolerance=0.01)), 1
        )

    def test_int_float_mix_is_numeric(self):
        self.assertEqual(compare_values({"n": 2}, {"n": 2.0}, ""), [])

    def test_bool_is_not_numeric(self):
        drifts = compare_values({"flag": True}, {"flag": 1}, "")
        self.assertEqual(drifts[0].kind, "type_changed")

    def test_nested_path(self):
        drifts = compare_values(
            {"filters": {"tags": ["a", "b"]}},
            {"filters": {"tags": ["a", "z"]}},
            "",
        )
        self.assertEqual(drifts[0].path, "filters.tags[1]")

    def test_list_shorter_is_missing(self):
        drifts = compare_values({"ids": [1, 2, 3]}, {"ids": [1]}, "")
        self.assertEqual(len(drifts), 2)
        self.assertTrue(all(d.kind == "missing" for d in drifts))

    def test_list_longer_exact_mode(self):
        drifts = compare_values({"ids": [1]}, {"ids": [1, 2]}, "", mode="exact")
        self.assertEqual(drifts[0].kind, "added")
        self.assertEqual(drifts[0].path, "ids[1]")

    def test_string_change(self):
        drifts = compare_values({"channel": "email"}, {"channel": "sms"}, "")
        self.assertIn("email", drifts[0].describe())
        self.assertIn("sms", drifts[0].describe())

    def test_none_handling(self):
        self.assertEqual(compare_values({"a": None}, {"a": None}, ""), [])
        drifts = compare_values({"a": None}, {"a": 1}, "")
        self.assertEqual(drifts[0].kind, "type_changed")


if __name__ == "__main__":
    unittest.main()
