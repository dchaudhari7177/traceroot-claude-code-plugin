import hmac
import json
import time

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from traceroot_observability import emit, state


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(state, "STATE_ROOT", tmp_path / "state")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_API_KEY", "fake-setup-key")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_HOST_URL", "https://example.org")
    monkeypatch.setattr(emit, "_resolve_git", lambda *_: (None, None))
    exp = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exp))
    monkeypatch.setattr(emit, "_tracer", lambda *_: (provider.get_tracer("test"), lambda: None))
    directory = tmp_path / ".config/traceroot/session-setup"
    directory.mkdir(parents=True)
    attempt = "a" * 32
    tag = hmac.digest(b"fake-setup-key", f"claude-code\0{attempt}\0https://example.org\0p".encode(),
                      "sha256").hex()
    config = dict(phase="waiting_for_turn", client="claude-code", attempt=attempt,
                  session="A", project="p", host="https://example.org", binding=tag,
                  armedAt=1, expiresAt=int(time.time() * 1000) + 10000)

    def write(**kw):
        (directory / "claude-code.json").write_text(json.dumps({**config, **kw}))
    write()
    return directory / attempt, exp, write


def submit(**kw):
    emit.dispatch({"hook_event_name": "UserPromptSubmit", "session_id": "A",
                   "prompt_id": "new", "prompt": "hello", **kw})


def test_receipt_links_the_actual_sdk_root_after_restart(setup, tmp_path):
    path, exp, _ = setup
    submit(session_id="sibling")
    submit(agent_id="child")
    assert not path.with_suffix(".turn").exists()
    submit()
    transcript = tmp_path / "session.jsonl"
    rows = []
    for index, pid in enumerate(("old", "new")):
        rows.extend([
            {"type": "user", "promptId": pid, "timestamp": f"2026-12-22T01:01:0{index}Z",
             "message": {"role": "user", "content": pid + "-prompt"}},
            {"type": "assistant", "timestamp": f"2026-12-22T01:01:0{index}.500Z",
             "message": {"role": "assistant", "content": "assistant reply"}},
        ])
    transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
    emit.dispatch(dict(hook_event_name="SessionEnd", session_id="A", transcript_path=str(transcript)))
    receipt = path.with_suffix(".receipt")
    out = json.loads(receipt.read_text())
    roots = [s for s in exp.get_finished_spans() if s.parent is None]
    assert len(roots) == 1
    assert out["turn"] == "new" and out["session"] == "A"
    assert out["trace"] == f"{roots[0].context.trace_id:032x}"
    assert out["root"] == f"{roots[0].context.span_id:016x}"
    assert receipt.stat().st_mode & 0o777 == 0o600
    for f in (receipt, path.with_suffix(".turn")):
        assert not any(s in f.read_text() for s in ("fake-setup-key", "new-prompt", "assistant reply"))


def test_marker_is_exact_and_only_claimed_once(setup):
    path, _, write = setup
    write(session=None)
    marker = "traceroot-verify-" + path.name
    submit(prompt="mention " + marker)
    assert not path.with_suffix(".turn").exists()
    submit(prompt=marker, prompt_id="a")
    submit(prompt=marker, session_id="B", prompt_id="b")
    assert json.loads(path.with_suffix(".turn").read_text())["turn"] == "a"


@pytest.mark.parametrize("change", [{"binding": "x"}, {"host": "other"}, {"expiresAt": 1}])
def test_invalid_destination_or_expiry(setup, change):
    path, _, write = setup
    write(**change)
    submit()
    assert not path.with_suffix(".turn").exists()


def test_only_new_cli_key_is_held_until_host_is_verified(setup, monkeypatch):
    from traceroot_observability.config import load_config

    path, _, _ = setup
    key = b"fake-setup-key"
    tag = hmac.digest(key, b"traceroot:session:destination", "sha256").hex()
    pin = path.parent / (tag + ".host")
    pin.write_text("")
    assert not load_config().api_key
    pin.write_text("https://example.org")
    assert load_config().api_key == key.decode()
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_HOST_URL", "https://other.invalid")
    assert not load_config().api_key
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TRACEROOT_API_KEY", "manual")
    assert load_config().api_key == "manual"
