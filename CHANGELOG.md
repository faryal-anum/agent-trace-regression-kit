# Changelog

## 1.0.0

First release.

- Golden trace comparison for AI agents: LCS tool-call sequence diff with
  missing, extra and reordered step detection.
- Recursive argument drift detection with numeric tolerance and subset or
  exact matching; optional step-result comparison.
- Safety checks: forbidden tools and approval-required tools with recorded
  approval evidence.
- Budgets for steps, tokens, cost and latency, plus usage-growth regression
  flags versus the golden run.
- Final-answer assertions: contains, not_contains, regex, numeric with
  tolerance (text or JSON path), required JSON keys, minimum length.
- Scored 0-100 release gate (minimum score and zero errors) for CI.
- Flakiness analysis across repeated runs: pass rate, score spread,
  tool-sequence stability and per-tool presence.
- CLI with `compare`, `gate`, `flakiness` and `demo` commands; text, JSON
  and self-contained HTML reports.
- Bundled refund-agent example traces and a 109-test unit suite.
- Pure Python 3.10+ standard library, zero dependencies.
