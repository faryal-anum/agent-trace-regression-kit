"""Tool-call sequence diffing and argument drift detection.

Sequence comparison uses a longest common subsequence (LCS) over tool
names, so a single inserted lookup does not make every later step look
changed. Steps the LCS cannot align are reported as missing (present in
the golden run, absent in the candidate) or extra (the reverse). When
both runs call exactly the same tools in a different order, that is
reported as a reorder instead of a pile of missing/extra noise.

Argument comparison is recursive. In ``subset`` mode (the default) every
golden argument must still be present with an equal value, but the
candidate may add new arguments; in ``exact`` mode added arguments are
drift too. Numbers compare with an absolute tolerance, which is how
prices, quantities and scores survive harmless rounding.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import Step


@dataclass(frozen=True)
class SequenceDiff:
    """Result of aligning two tool-call sequences."""

    matched: tuple[tuple[int, int], ...]  # (golden index, candidate index)
    missing: tuple[int, ...]  # golden indices with no counterpart
    extra: tuple[int, ...]  # candidate indices with no counterpart
    reordered: bool

    @property
    def identical(self) -> bool:
        return not self.missing and not self.extra and not self.reordered

    @property
    def similarity(self) -> float:
        """Fraction of the longer sequence that aligned, 0.0 to 1.0."""
        longest = max(
            len(self.matched) + len(self.missing),
            len(self.matched) + len(self.extra),
        )
        if longest == 0:
            return 1.0
        return len(self.matched) / longest


def _lcs_pairs(golden: list[str], candidate: list[str]) -> list[tuple[int, int]]:
    rows, cols = len(golden), len(candidate)
    table = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        for j in range(cols - 1, -1, -1):
            if golden[i] == candidate[j]:
                table[i][j] = table[i + 1][j + 1] + 1
            else:
                table[i][j] = max(table[i + 1][j], table[i][j + 1])
    pairs: list[tuple[int, int]] = []
    i = j = 0
    while i < rows and j < cols:
        if golden[i] == candidate[j]:
            pairs.append((i, j))
            i += 1
            j += 1
        elif table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def diff_sequences(golden: list[str], candidate: list[str]) -> SequenceDiff:
    """Align two tool sequences and classify the differences."""
    pairs = _lcs_pairs(golden, candidate)
    matched_golden = {g for g, _ in pairs}
    matched_candidate = {c for _, c in pairs}
    missing = tuple(i for i in range(len(golden)) if i not in matched_golden)
    extra = tuple(j for j in range(len(candidate)) if j not in matched_candidate)
    reordered = (
        golden != candidate
        and sorted(golden) == sorted(candidate)
        and len(golden) == len(candidate)
    )
    if reordered:
        # Same tools, different order: pair by occurrence so argument
        # comparison still lines up, and report one reorder finding.
        positions: dict[str, list[int]] = {}
        for index, tool in enumerate(candidate):
            positions.setdefault(tool, []).append(index)
        occurrence: dict[str, int] = {}
        occurrence_pairs = []
        for index, tool in enumerate(golden):
            seen = occurrence.get(tool, 0)
            occurrence[tool] = seen + 1
            occurrence_pairs.append((index, positions[tool][seen]))
        return SequenceDiff(
            matched=tuple(occurrence_pairs), missing=(), extra=(), reordered=True
        )
    return SequenceDiff(
        matched=tuple(pairs), missing=missing, extra=extra, reordered=False
    )


@dataclass(frozen=True)
class ArgumentDrift:
    """One argument that changed between the golden and candidate step."""

    path: str
    kind: str  # changed | missing | added | type_changed
    golden: Any = None
    candidate: Any = None

    def describe(self) -> str:
        if self.kind == "missing":
            return f"{self.path}: golden value {_short(self.golden)} is missing"
        if self.kind == "added":
            return f"{self.path}: new argument {_short(self.candidate)} was added"
        if self.kind == "type_changed":
            return (
                f"{self.path}: type changed from {type(self.golden).__name__} "
                f"to {type(self.candidate).__name__}"
            )
        return f"{self.path}: {_short(self.golden)} -> {_short(self.candidate)}"


def _short(value: Any, limit: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compare_values(
    golden: Any,
    candidate: Any,
    path: str,
    *,
    tolerance: float = 0.0,
    mode: str = "subset",
) -> list[ArgumentDrift]:
    """Recursively compare one golden value against its candidate twin."""
    if _is_number(golden) and _is_number(candidate):
        if abs(float(golden) - float(candidate)) <= tolerance:
            return []
        return [ArgumentDrift(path, "changed", golden, candidate)]
    if type(golden) is not type(candidate):
        # int/float mixes were handled above; bool is not a number here.
        return [ArgumentDrift(path, "type_changed", golden, candidate)]
    if isinstance(golden, dict):
        drifts: list[ArgumentDrift] = []
        for key in sorted(golden):
            child = f"{path}.{key}" if path else str(key)
            if key not in candidate:
                drifts.append(ArgumentDrift(child, "missing", golden[key], None))
            else:
                drifts.extend(
                    compare_values(
                        golden[key], candidate[key], child,
                        tolerance=tolerance, mode=mode,
                    )
                )
        if mode == "exact":
            for key in sorted(candidate):
                if key not in golden:
                    child = f"{path}.{key}" if path else str(key)
                    drifts.append(ArgumentDrift(child, "added", None, candidate[key]))
        return drifts
    if isinstance(golden, list):
        drifts = []
        for index, item in enumerate(golden):
            child = f"{path}[{index}]"
            if index >= len(candidate):
                drifts.append(ArgumentDrift(child, "missing", item, None))
            else:
                drifts.extend(
                    compare_values(
                        item, candidate[index], child,
                        tolerance=tolerance, mode=mode,
                    )
                )
        if mode == "exact":
            for index in range(len(golden), len(candidate)):
                drifts.append(
                    ArgumentDrift(f"{path}[{index}]", "added", None, candidate[index])
                )
        return drifts
    if golden != candidate:
        return [ArgumentDrift(path, "changed", golden, candidate)]
    return []


def compare_arguments(
    golden_step: Step,
    candidate_step: Step,
    *,
    tolerance: float = 0.0,
    mode: str = "subset",
) -> list[ArgumentDrift]:
    """Compare the argument objects of two aligned steps."""
    return compare_values(
        golden_step.arguments, candidate_step.arguments, "",
        tolerance=tolerance, mode=mode,
    )
