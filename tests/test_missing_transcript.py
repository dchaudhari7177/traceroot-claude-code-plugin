"""
A missing transcript (as under --no-session-persistence) is reported, not silent.

Stop returns MISSING_TRANSCRIPT_WARNING once per session for the hook script to
print as {"systemMessage": ...}; SessionEnd only debug-logs.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from traceroot_observability import emit, state

HOOK = os.path.join(os.path.dirname(__file__), "..", "hooks", "traceroot_hook.py")
FIXTURE = Path(__file__).parent / "fixtures" / "simple-session" / "transcript.jsonl"
SID = "missing-transcript-sess"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr(emit, "_SETTLE_TIMEOUT_S", 0.01)
    monkeypatch.setenv("TRACEROOT_API_KEY", "test-key")
    monkeypatch.setenv("TRACEROOT_PLUGIN_DEBUG", "1")

    def no_tracer(cfg, git):
        raise AssertionError("nothing should be emitted")

    monkeypatch.setattr(emit, "_tracer", no_tracer)
    monkeypatch.setattr(emit, "_resolve_git", lambda payload, st: ("o/r", "abc"))
    return tmp_path


def _debug_lines(tmp_path):
    log = tmp_path / "state" / "debug.log"
    if not log.exists():
        return []
    return [ln for ln in log.read_text().splitlines() if "transcript missing" in ln]


def _stop(tpath=None, **extra):
    p = {"hook_event_name": "Stop", "session_id": SID, "last_assistant_message": "ok", **extra}
    if tpath is not None:
        p["transcript_path"] = str(tpath)
    return p


def test_no_transcript_path_warns_and_logs(env):
    assert emit.dispatch(_stop()) == emit.MISSING_TRANSCRIPT_WARNING
    assert len(_debug_lines(env)) == 1


def test_absent_transcript_file_warns(env):
    assert emit.dispatch(_stop(env / "nope.jsonl")) == emit.MISSING_TRANSCRIPT_WARNING
    assert len(_debug_lines(env)) == 1


def test_warns_once_per_session(env):
    tpath = env / "nope.jsonl"
    assert emit.dispatch(_stop(tpath)) == emit.MISSING_TRANSCRIPT_WARNING
    assert emit.dispatch(_stop(tpath)) is None
    assert emit.dispatch(_stop(tpath)) is None
    assert len(_debug_lines(env)) == 3
    assert (env / "state" / SID / ".warned").exists()
    # The sentinel is not a SessionState field: state.json is untouched.
    assert not (env / "state" / SID / "state.json").exists()


def test_session_end_never_warns(env):
    end = {
        "hook_event_name": "SessionEnd",
        "session_id": SID,
        "transcript_path": str(env / "nope.jsonl"),
    }
    assert emit.dispatch(end) is None
    assert len(_debug_lines(env)) == 1
    assert not (env / "state" / SID / ".warned").exists()
    # A later Stop still warns; a SessionEnd after it does not.
    assert emit.dispatch(_stop(env / "nope.jsonl")) == emit.MISSING_TRANSCRIPT_WARNING
    assert emit.dispatch(end) is None
    assert len(_debug_lines(env)) == 3


def test_no_warning_without_api_key(env, monkeypatch):
    monkeypatch.delenv("TRACEROOT_API_KEY")
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_API_KEY", raising=False)
    assert emit.dispatch(_stop(env / "nope.jsonl")) is None


def test_no_warning_without_session_id(env):
    p = _stop(env / "nope.jsonl")
    p.pop("session_id")
    assert emit.dispatch(p) is None


def test_no_warning_when_transcript_exists(env, monkeypatch):
    emitted = []

    def fake_tracer(cfg, git):
        from opentelemetry.sdk.trace import TracerProvider

        emitted.append(1)
        return TracerProvider().get_tracer("t"), (lambda: None)

    monkeypatch.setattr(emit, "_tracer", fake_tracer)
    p = {"hook_event_name": "Stop", "session_id": SID, "transcript_path": str(FIXTURE)}
    assert emit.dispatch(p) is None
    assert emitted  # the normal path ran


def test_no_warning_when_transcript_has_no_complete_asks(env):
    tpath = env / "empty.jsonl"
    tpath.write_text("")
    p = {"hook_event_name": "Stop", "session_id": SID, "transcript_path": str(tpath)}
    assert emit.dispatch(p) is None
    assert _debug_lines(env) == []


# ---------------------------------------------------------------------------
# Hook script stdout
# ---------------------------------------------------------------------------


def _run_hook(tmp_path, payload, api_key):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("CLAUDE_PLUGIN_OPTION_") and not k.startswith("TRACEROOT_")
    }
    env["HOME"] = str(tmp_path)  # STATE_ROOT = ~/.claude/state/traceroot
    if api_key:
        env["TRACEROOT_API_KEY"] = api_key
        env["TRACEROOT_HOST_URL"] = "http://127.0.0.1:9"
    p = subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        timeout=60,
    )
    assert p.returncode == 0
    return p.stdout


def test_hook_stdout_empty_without_api_key(tmp_path):
    payload = {
        "hook_event_name": "Stop",
        "session_id": SID,
        "transcript_path": str(tmp_path / "nope.jsonl"),
    }
    assert _run_hook(tmp_path, payload, None) == ""


def test_hook_stdout_empty_when_transcript_exists(tmp_path):
    tpath = tmp_path / "empty.jsonl"
    tpath.write_text("")
    payload = {"hook_event_name": "Stop", "session_id": SID, "transcript_path": str(tpath)}
    assert _run_hook(tmp_path, payload, "test-key") == ""


def test_hook_stdout_is_one_system_message_when_transcript_missing(tmp_path):
    payload = {
        "hook_event_name": "Stop",
        "session_id": SID,
        "transcript_path": str(tmp_path / "nope.jsonl"),
    }
    out = _run_hook(tmp_path, payload, "test-key")
    assert json.loads(out) == {"systemMessage": emit.MISSING_TRANSCRIPT_WARNING}
    assert "test-key" not in out
    # Second Stop of the same session: silent.
    assert _run_hook(tmp_path, payload, "test-key") == ""
    # SessionEnd: silent.
    payload["hook_event_name"] = "SessionEnd"
    assert _run_hook(tmp_path, payload, "test-key") == ""
