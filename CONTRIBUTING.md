# Contributing

Thanks for your interest in improving the Agent Trace Regression Kit.

## Ground rules

- **Zero dependencies.** The package is pure Python 3.10+ standard library;
  please keep it that way so it drops into any CI pipeline.
- **Deterministic and offline.** No network calls, no model calls, no
  randomness in comparisons. Same traces in, same verdict out.
- **Honest scope.** The kit compares recorded traces; it does not execute
  agents. Features should respect that boundary.

## Development setup

```bash
git clone https://github.com/faryal-anum/agent-trace-regression-kit.git
cd agent-trace-regression-kit
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m agent_trace_regression demo
```

## Making changes

1. Add or update tests for every behaviour change; the suite should stay
   green and fast.
2. New checks should be small pure functions returning `Finding` objects
   with a stable, uppercase `code` and a clear message.
3. New assertion types belong in `check_assertion` in
   `src/agent_trace_regression/assertions.py`, with tests and a README row.
4. Keep trace-format changes backwards compatible: accept new aliases
   rather than renaming existing fields.
5. Update `CHANGELOG.md` under an "Unreleased" heading.

## Reporting issues

Include the golden trace, the candidate trace (scrub anything sensitive),
the policy if you use one, the command you ran, and the output you got
versus what you expected.
