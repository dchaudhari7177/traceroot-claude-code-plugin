import pytest


@pytest.fixture(autouse=True)
def _clear_per_run_trace_env(monkeypatch):
    """Per-run trace env vars from a developer shell must not alter tests."""
    monkeypatch.delenv("TRACEROOT_TRACE_NAME", raising=False)
    monkeypatch.delenv("TRACEROOT_TRACE_METADATA", raising=False)
