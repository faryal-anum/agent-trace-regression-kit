# Design notes

## Problem

Agent behaviour regressions are action regressions. A model or prompt change
rarely breaks the final sentence first; it breaks the path: a verification
step disappears, an argument value drifts, an approval is skipped, a tool
that should never run gets called, or the run quietly costs three times as
much. Text-only evaluation cannot see any of that, and live re-execution in
CI is slow, flaky and framework-bound.

## Approach

Split the problem at the recording boundary:

1. **Record** (your framework's job): capture a known-good run as JSON:
   task, ordered steps (tool, arguments, result, approval, latency), final
   answer, and usage totals. Store it in version control next to the code.
2. **Compare** (this kit's job): deterministically diff a candidate trace
   against the golden one under an explicit policy, score the findings, and
   gate the release on the result.

Because comparison is pure and offline, it runs in milliseconds, needs no
API keys, and produces the same verdict on every machine.

## Key decisions

### LCS sequence alignment

Tool sequences are aligned with a longest common subsequence over tool
names. Index-by-index comparison would report every step after a single
insertion as changed; LCS reports exactly one extra step. Unaligned golden
steps are `TOOL_MISSING` (error: the agent stopped doing something it used
to do), unaligned candidate steps are `TOOL_EXTRA` (warning: new behaviour
may be legitimate, but it should be visible).

When both sequences contain the same multiset of tools in a different
order, the diff is reported as a single `TOOLS_REORDERED` warning and steps
are paired by occurrence for argument comparison. Order matters for safety
(check before refund), so it is never silently ignored, but it is also not
inflated into a pile of missing/extra errors.

### Argument drift: subset by default, exact on request

Agents legitimately add arguments as tools evolve, so the default
`subset` mode requires every golden argument to survive with an equal
value while tolerating additions. `exact` mode flags additions as drift
for high-assurance flows. Comparison is recursive with JSON-style paths
(`filters.tags[1]`), distinguishes type changes from value changes, treats
booleans as non-numeric (Python's `True == 1` is a trap here), and applies
an absolute numeric tolerance so prices and scores survive rounding.

### Approvals are data, not vibes

A tool listed in `approval_required_tools` must show evidence of approval
in the trace: either `approved: true` on the step or the tool name in the
trace-level `approvals` list. Absence of evidence is an error. This makes
human-in-the-loop guarantees testable after the fact.

### Budgets and growth are separate checks

Absolute budgets (`max_tokens`, `max_cost_usd`, ...) answer "is this run
acceptable at all?" Growth-versus-golden checks answer "did this change
make runs much more expensive than the known-good baseline?" Growth beyond
`regression_threshold_pct` (default 50%) is a warning; beyond twice the
threshold it is an error. Both matter: a run can be under budget and still
be a 3x cost regression.

### Answer assertions instead of answer equality

Final answers are worded differently every run, so exact matching would
cry wolf. Assertions pin what must stay true: required identifiers
(`contains`), shapes (`regex`), amounts (`numeric` with tolerance, in text
or at a JSON path), structure (`json_required_keys`), and forbidden
content (`not_contains`). With no assertions configured, a changed answer
is only an info note nudging you to write some.

### Scoring and the gate

Errors deduct 15, warnings 5, info 1. The gate requires both the minimum
score and zero errors. The zero-error rule is the important half: averages
must never launder a forbidden tool call or a missing approval into a
pass.

### Flakiness

Repeated candidate runs are each compared to the golden trace. The summary
reports pass rate, score spread, the number of distinct tool sequences,
sequence stability (share of runs following the modal sequence), and
per-tool presence. Verdicts: `stable`, `mostly stable` (pass rate at
least 80%), `flaky`, `consistently failing`. This separates "the change
broke the agent" from "the agent was never reliable here".

## Non-goals

- Executing agents or calling models.
- Semantic judging of answer quality (use assertions, or a judge tool,
  for that; this kit checks behaviour and explicit answer properties).
- Framework-specific trace capture; the JSON format is the integration
  point, with aliases for common field names.

## Extending

New checks are small pure functions returning `Finding` objects; add them
in `assertions.py` (or a sibling module) and wire them into
`compare_traces` in `gate.py`. New assertion types slot into
`check_assertion`. Keep everything deterministic and dependency-free.
