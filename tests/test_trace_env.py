"""
Tests for the per-run TRACEROOT_TRACE_NAME / TRACEROOT_TRACE_METADATA env vars.

A test harness sets these on each `claude -p` invocation so every trace from
that run shows the test name and per-run metadata.
"""

import json
from pathlib import Path

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from traceroot_observability import config, emit, spans, state

FIXTURES = Path(__file__).parent / "fixtures" / "simple-session"
SESSION_ID = "fix-sess-0001-0000-0000-000000000001"
DEFAULT_NAME = "Claude Code Turn"
META_ATTR = "traceroot.trace.metadata"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _replay(tmp_path, monkeypatch):
    """Run SubagentStop + SessionEnd over the simple-session fixture.

    The fixture has two asks; the second launches a Task sub-agent whose own
    spans nest under the Task tool span.
    """
    monkeypatch.setattr(state, "STATE_ROOT", tmp_path)
    monkeypatch.setenv("TRACEROOT_API_KEY", "test-key")
    exp = InMemorySpanExporter()

    def fake_tracer(cfg, git):
        prov = TracerProvider()
        prov.add_span_processor(SimpleSpanProcessor(exp))
        return prov.get_tracer("traceroot.claude-code"), (lambda: None)

    monkeypatch.setattr(emit, "_tracer", fake_tracer)
    monkeypatch.setattr(emit, "_resolve_git", lambda payload, st: ("o/r", "abc"))
    emit.handle_subagent_stop({
        "hook_event_name": "SubagentStop",
        "session_id": SESSION_ID,
        "agent_transcript_path": str(FIXTURES / "subagents" / "agent-sub001.jsonl"),
        "tool_use_id": "tu-task-001",
    })
    emit.handle_session_end({
        "hook_event_name": "SessionEnd",
        "session_id": SESSION_ID,
        "transcript_path": str(FIXTURES / "transcript.jsonl"),
    })
    return exp.get_finished_spans()


def _roots(finished):
    return [s for s in finished if s.parent is None]


def _parent_label(by_id, span):
    if span.parent is None:
        return None
    parent = by_id[span.parent.span_id]
    return "<root>" if parent.parent is None else parent.name


def _snapshot(finished, children_only=False):
    """Comparable view of a span list: names, attrs, parent links by name."""
    by_id = {s.context.span_id: s for s in finished}
    return sorted(
        (
            s.name,
            _parent_label(by_id, s),
            tuple(sorted((k, repr(v)) for k, v in s.attributes.items())),
            s.start_time,
            s.end_time,
        )
        for s in finished
        if not (children_only and s.parent is None)
    )


def _enable_debug(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_ROOT", tmp_path)
    monkeypatch.setenv("TRACEROOT_PLUGIN_DEBUG", "1")


def _metadata_debug_lines(tmp_path):
    log = tmp_path / "debug.log"
    if not log.exists():
        return []
    return [ln for ln in log.read_text().splitlines() if "TRACEROOT_TRACE_METADATA" in ln]


# ---------------------------------------------------------------------------
# Config parsing
# ---------------------------------------------------------------------------

def test_unset_vars_give_none():
    assert config.load_trace_overrides() == (None, None)


def test_trace_name_is_stripped(monkeypatch):
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "  search_basic \n")
    assert config.load_trace_overrides()[0] == "search_basic"


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_blank_trace_name_falls_back_to_default(monkeypatch, value):
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", value)
    assert config.load_trace_overrides()[0] is None


def test_long_trace_name_is_capped(monkeypatch):
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "x" * 500)
    assert config.load_trace_overrides()[0] == "x" * config.TRACE_NAME_MAX_CHARS


def test_plugin_option_prefix_is_not_read_for_trace_vars(monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_TRACE_NAME", "from_option")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_TRACE_METADATA", '{"a":"b"}')
    assert config.load_trace_overrides() == (None, None)


def test_metadata_object_is_compacted(monkeypatch):
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", '{ "test": "search_basic",  "suite": "smoke" }')
    assert config.load_trace_overrides()[1] == '{"test":"search_basic","suite":"smoke"}'


def test_invalid_metadata_json_ignored_with_one_debug_line(tmp_path, monkeypatch):
    _enable_debug(tmp_path, monkeypatch)
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", '{"test": secret-value')
    assert config.load_trace_overrides()[1] is None
    lines = _metadata_debug_lines(tmp_path)
    assert len(lines) == 1
    assert "secret-value" not in lines[0]


@pytest.mark.parametrize("value", ['["a", "b"]', '"just a string"', "42", "null", "true"])
def test_non_object_metadata_ignored(tmp_path, monkeypatch, value):
    _enable_debug(tmp_path, monkeypatch)
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", value)
    assert config.load_trace_overrides()[1] is None
    assert len(_metadata_debug_lines(tmp_path)) == 1


def test_oversize_metadata_dropped_whole(tmp_path, monkeypatch):
    _enable_debug(tmp_path, monkeypatch)
    big = json.dumps({"blob": "x" * config.TRACE_METADATA_MAX_CHARS})
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", big)
    assert config.load_trace_overrides()[1] is None
    assert len(_metadata_debug_lines(tmp_path)) == 1


def test_metadata_at_cap_is_kept(monkeypatch):
    overhead = len('{"k":""}')
    value = json.dumps({"k": "x" * (config.TRACE_METADATA_MAX_CHARS - overhead)})
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", value)
    meta = config.load_trace_overrides()[1]
    assert meta is not None and len(meta) == config.TRACE_METADATA_MAX_CHARS


def test_metadata_independent_of_max_chars(monkeypatch):
    monkeypatch.setenv("TRACEROOT_PLUGIN_MAX_CHARS", "10")
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", '{"test":"search_basic","suite":"smoke"}')
    assert config.load_trace_overrides()[1] == '{"test":"search_basic","suite":"smoke"}'


# ---------------------------------------------------------------------------
# End-to-end emission (Stop / SessionEnd pipeline)
# ---------------------------------------------------------------------------

def test_unset_vars_leave_spans_unchanged(tmp_path, monkeypatch):
    baseline = _replay(tmp_path / "a", monkeypatch)
    roots = _roots(baseline)
    assert len(roots) == 2
    assert all(r.name == DEFAULT_NAME for r in roots)
    assert all(META_ATTR not in s.attributes for s in baseline)
    # Blank values behave exactly like unset ones.
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "   ")
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", "")
    again = _replay(tmp_path / "b", monkeypatch)
    assert _snapshot(again) == _snapshot(baseline)


def test_trace_name_and_metadata_on_every_ask_root(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "search_basic")
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", '{"test": "search_basic", "suite": "smoke"}')
    finished = _replay(tmp_path, monkeypatch)
    roots = _roots(finished)
    assert len(roots) == 2
    for root in roots:
        assert root.name == "search_basic"
        assert root.attributes[META_ATTR] == '{"test":"search_basic","suite":"smoke"}'
        assert root.attributes["tag.claude-code"] is True


def test_children_including_subagent_spans_keep_their_names(tmp_path, monkeypatch):
    baseline = _replay(tmp_path / "a", monkeypatch)
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "search_basic")
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", '{"test":"search_basic"}')
    named = _replay(tmp_path / "b", monkeypatch)

    children = [s for s in named if s.parent is not None]
    assert children
    assert all(s.name != "search_basic" for s in children)
    assert all(META_ATTR not in s.attributes for s in children)
    # Sub-agent LLM spans (nested under the Task tool span) are still emitted.
    sub_llm = [s for s in children
               if s.attributes.get(spans.OI["KIND"]) == "LLM"
               and s.attributes.get(spans.OI["MODEL"]) == "claude-haiku-4-5"]
    assert sub_llm, "sub-agent LLM spans should still be in the trace"
    # Every non-root span is identical to the unset run.
    assert _snapshot(baseline, children_only=True) == _snapshot(named, children_only=True)


def test_invalid_metadata_still_emits_trace(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACEROOT_PLUGIN_DEBUG", "1")
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "search_basic")
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", "not json")
    finished = _replay(tmp_path, monkeypatch)
    roots = _roots(finished)
    assert len(roots) == 2
    assert all(r.name == "search_basic" for r in roots)
    assert all(META_ATTR not in s.attributes for s in finished)
    assert len(_metadata_debug_lines(tmp_path)) == 1


def test_build_ask_spans_keywords_default_to_unchanged():
    """Existing positional call sites keep working; new params are keyword-only."""
    import inspect
    params = inspect.signature(spans.build_ask_spans).parameters
    assert params["trace_name"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["trace_metadata"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["trace_name"].default is None
    assert params["trace_metadata"].default is None


# ---------------------------------------------------------------------------
# Hostile values: never raise, never lose a trace, always encodable
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["[" * 100000, '{"a":' * 100000])
def test_deeply_nested_metadata_ignored(tmp_path, monkeypatch, value):
    _enable_debug(tmp_path, monkeypatch)
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", value)
    assert config.load_trace_overrides() == (None, None)
    assert len(_metadata_debug_lines(tmp_path)) == 1


def test_deeply_nested_metadata_still_emits_every_trace(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", "[" * 100000)
    finished = _replay(tmp_path, monkeypatch)
    assert len(_roots(finished)) == 2
    assert all(META_ATTR not in s.attributes for s in finished)


def test_override_failure_never_raises(tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("unexpected")
    monkeypatch.setattr(config, "_trace_name", boom)
    monkeypatch.setattr(config, "_trace_metadata", boom)
    assert config.load_trace_overrides() == (None, None)


@pytest.mark.parametrize("value", ['{"score": NaN}', '{"score": Infinity}', '{"a": {"b": -Infinity}}'])
def test_nan_and_infinity_metadata_ignored(tmp_path, monkeypatch, value):
    _enable_debug(tmp_path, monkeypatch)
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", value)
    assert config.load_trace_overrides()[1] is None
    assert len(_metadata_debug_lines(tmp_path)) == 1


def test_lone_surrogate_in_name_is_replaced(monkeypatch):
    # What os.environ yields on POSIX for TRACEROOT_TRACE_NAME=$'caf\xe9'.
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "caf\udce9")
    name = config.load_trace_overrides()[0]
    name.encode("utf-8")  # must not raise
    assert name.startswith("caf") and "\udce9" not in name


@pytest.mark.parametrize("value", ['{"k": "caf\udce9"}', '{"k": "\\ud800"}', '{"caf\udce9": "v"}'])
def test_lone_surrogate_in_metadata_is_replaced(monkeypatch, value):
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", value)
    meta = config.load_trace_overrides()[1]
    meta.encode("utf-8")  # must not raise
    assert isinstance(json.loads(meta), dict)


def test_non_ascii_metadata_kept_verbatim(monkeypatch):
    monkeypatch.setenv("TRACEROOT_TRACE_METADATA", '{"k": "café"}')
    monkeypatch.setenv("TRACEROOT_TRACE_NAME", "café")
    assert config.load_trace_overrides() == ("café", '{"k":"café"}')
