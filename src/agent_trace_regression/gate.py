"""Scoring, the release gate, and flakiness analysis across repeated runs."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from .assertions import (
    Finding,
    check_assertions,
    check_budgets,
    check_safety,
    check_usage_regression,
)
from .diff import compare_arguments, compare_values, diff_sequences
from .models import Policy, Trace

DEDUCTIONS = {"error": 15, "warning": 5, "info": 1}


def score_findings(findings: Iterable[Finding]) -> int:
    """Score 0-100: errors cost 15, warnings 5, info notes 1."""
    score = 100 - sum(DEDUCTIONS[f.severity] for f in findings)
    return max(0, min(100, score))


def grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


@dataclass(frozen=True)
class Comparison:
    """The full result of comparing one candidate trace to the golden run."""

    golden: Trace
    candidate: Trace
    policy: Policy
    findings: tuple[Finding, ...]
    score: int
    sequence_similarity: float

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def infos(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "info"]

    @property
    def passed(self) -> bool:
        """The release gate: minimum score reached and no errors."""
        return self.score >= self.policy.min_score and not self.errors

    @property
    def grade(self) -> str:
        return grade(self.score)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.golden.task,
            "golden_id": self.golden.trace_id,
            "candidate_id": self.candidate.trace_id,
            "score": self.score,
            "grade": self.grade,
            "passed": self.passed,
            "min_score": self.policy.min_score,
            "sequence_similarity": round(self.sequence_similarity, 4),
            "golden_tools": self.golden.tool_sequence,
            "candidate_tools": self.candidate.tool_sequence,
            "golden_usage": self.golden.usage.to_dict(),
            "candidate_usage": self.candidate.usage.to_dict(),
            "counts": {
                "errors": len(self.errors),
                "warnings": len(self.warnings),
                "info": len(self.infos),
            },
            "findings": [finding.to_dict() for finding in self.findings],
        }


def compare_traces(
    golden: Trace, candidate: Trace, policy: Policy | None = None
) -> Comparison:
    """Compare a candidate trace against the golden trace under a policy."""
    policy = policy or Policy()
    findings: list[Finding] = []

    if golden.task and candidate.task and golden.task != candidate.task:
        findings.append(Finding(
            "TASK_MISMATCH", "warning",
            "candidate task text differs from the golden task; "
            "make sure both runs attempted the same job",
            "task",
        ))

    sequence = diff_sequences(golden.tool_sequence, candidate.tool_sequence)
    if sequence.reordered:
        findings.append(Finding(
            "TOOLS_REORDERED", "warning",
            "the same tools ran in a different order: "
            f"{' -> '.join(golden.tool_sequence)} became "
            f"{' -> '.join(candidate.tool_sequence)}",
            "steps",
        ))
    for index in sequence.missing:
        findings.append(Finding(
            "TOOL_MISSING", "error",
            f"golden step {index} '{golden.steps[index].tool}' never ran",
            f"steps[{index}]",
        ))
    for index in sequence.extra:
        findings.append(Finding(
            "TOOL_EXTRA", "warning",
            f"extra step {index} '{candidate.steps[index].tool}' "
            "has no golden counterpart",
            f"steps[{index}]",
        ))

    for golden_index, candidate_index in sequence.matched:
        golden_step = golden.steps[golden_index]
        candidate_step = candidate.steps[candidate_index]
        where = f"steps[{candidate_index}] {candidate_step.tool}"
        for drift in compare_arguments(
            golden_step, candidate_step,
            tolerance=policy.numeric_tolerance, mode=policy.argument_mode,
        ):
            severity = "warning" if drift.kind == "added" else "error"
            findings.append(Finding(
                "ARGUMENT_DRIFT", severity,
                f"{candidate_step.tool} argument drift: {drift.describe()}",
                where,
            ))
        if policy.check_results and golden_step.result is not None:
            for drift in compare_values(
                golden_step.result, candidate_step.result, "result",
                tolerance=policy.numeric_tolerance, mode=policy.argument_mode,
            ):
                findings.append(Finding(
                    "RESULT_DRIFT", "warning",
                    f"{candidate_step.tool} result drift: {drift.describe()}",
                    where,
                ))

    findings.extend(check_safety(candidate, policy))
    findings.extend(check_budgets(candidate, policy))
    findings.extend(check_usage_regression(golden, candidate, policy))
    findings.extend(check_assertions(candidate, policy))

    if not policy.assertions:
        if candidate.final_answer is None and golden.final_answer is not None:
            findings.append(Finding(
                "FINAL_ANSWER_MISSING", "error",
                "candidate produced no final answer", "final_answer",
            ))
        elif candidate.final_answer_text() != golden.final_answer_text():
            findings.append(Finding(
                "FINAL_ANSWER_CHANGED", "info",
                "final answer wording changed; add policy assertions to "
                "pin down what must stay true",
                "final_answer",
            ))

    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order[f.severity], f.code, f.where))
    return Comparison(
        golden=golden,
        candidate=candidate,
        policy=policy,
        findings=tuple(findings),
        score=score_findings(findings),
        sequence_similarity=sequence.similarity,
    )


@dataclass(frozen=True)
class Flakiness:
    """Stability of repeated candidate runs against one golden trace."""

    runs: int
    passed_runs: int
    scores: tuple[int, ...]
    distinct_sequences: int
    modal_sequence: tuple[str, ...]
    modal_share: float
    tool_presence: dict[str, float]

    @property
    def pass_rate(self) -> float:
        return self.passed_runs / self.runs if self.runs else 0.0

    @property
    def mean_score(self) -> float:
        return sum(self.scores) / len(self.scores) if self.scores else 0.0

    @property
    def min_score(self) -> int:
        return min(self.scores) if self.scores else 0

    @property
    def sequence_stability(self) -> float:
        """Share of runs that followed the most common tool sequence."""
        return self.modal_share

    @property
    def verdict(self) -> str:
        if self.runs == 0:
            return "no runs"
        if self.pass_rate == 1.0 and self.sequence_stability == 1.0:
            return "stable"
        if self.pass_rate >= 0.8:
            return "mostly stable"
        if self.pass_rate > 0:
            return "flaky"
        return "consistently failing"

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "passed_runs": self.passed_runs,
            "pass_rate": round(self.pass_rate, 4),
            "scores": list(self.scores),
            "mean_score": round(self.mean_score, 2),
            "min_score": self.min_score,
            "distinct_sequences": self.distinct_sequences,
            "modal_sequence": list(self.modal_sequence),
            "sequence_stability": round(self.sequence_stability, 4),
            "tool_presence": {
                tool: round(share, 4)
                for tool, share in sorted(self.tool_presence.items())
            },
            "verdict": self.verdict,
        }


def analyse_flakiness(
    golden: Trace, candidates: Iterable[Trace], policy: Policy | None = None
) -> Flakiness:
    """Compare many candidate runs to the golden trace and summarise."""
    policy = policy or Policy()
    candidates = list(candidates)
    comparisons = [compare_traces(golden, c, policy) for c in candidates]
    sequences = [tuple(c.tool_sequence) for c in candidates]
    counter = Counter(sequences)
    modal_sequence, modal_count = (
        counter.most_common(1)[0] if counter else ((), 0)
    )
    presence: Counter[str] = Counter()
    for candidate in candidates:
        for tool in set(candidate.tool_sequence):
            presence[tool] += 1
    runs = len(candidates)
    return Flakiness(
        runs=runs,
        passed_runs=sum(1 for c in comparisons if c.passed),
        scores=tuple(c.score for c in comparisons),
        distinct_sequences=len(counter),
        modal_sequence=tuple(modal_sequence),
        modal_share=modal_count / runs if runs else 0.0,
        tool_presence={
            tool: count / runs for tool, count in presence.items()
        } if runs else {},
    )
