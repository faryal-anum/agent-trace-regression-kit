"""Allow ``python -m agent_trace_regression``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
