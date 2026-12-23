"""Private local handoff to traceroot sessions status, never a second export."""

import hmac
import json
import os
import re
import time
from pathlib import Path


def allows_destination(key, host):
    """New CLI keys only activate once the approved host is read back."""
    tag = hmac.digest(key.encode(), b"traceroot:session:destination", "sha256").hex()
    pin = Path.home() / ".config" / "traceroot" / "session-setup" / (tag + ".host")
    try:
        return pin.read_text() == host
    except FileNotFoundError:
        return True  # Manual key.
    except (OSError, ValueError):
        return False


def _now():
    return time.time_ns() // 1_000_000


def _active(cfg):
    directory = Path.home() / ".config" / "traceroot" / "session-setup"
    attempt = json.loads((directory / "claude-code.json").read_text())
    if (attempt["client"] != "claude-code" or attempt["phase"] != "waiting_for_turn"
            or not re.fullmatch("[a-f0-9]{32}", attempt["attempt"])
            or cfg.host_url != attempt["host"]
            or not attempt["armedAt"] <= _now() < attempt["expiresAt"]):
        return None
    data = "\0".join(attempt[k] for k in ("client", "attempt", "host", "project"))
    if not hmac.compare_digest(hmac.digest(cfg.api_key.encode(), data.encode(), "sha256").hex(),
                               attempt["binding"]):
        return None
    return directory / attempt["attempt"], attempt


def _write_once(path, record):
    # The first matching window wins. A concurrent status read of a partial
    # file is pending. No credential or transcript goes into this directory.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(record, f)


def bind_turn(cfg, payload):
    if payload.get("agent_id"):
        return
    try:
        active = _active(cfg)
        if not active:
            return
        path, attempt = active
        if attempt.get("session"):
            if payload["session_id"] != attempt["session"]:
                return
        elif str(payload.get("prompt", "")).strip() != "traceroot-verify-" + attempt["attempt"]:
            return
        _write_once(path.with_suffix(".turn"), {
            "session": payload["session_id"], "turn": payload["prompt_id"], "submittedAt": _now(),
        })
    except (OSError, KeyError, ValueError, TypeError):
        pass  # Absent, expired, already bound or unreadable: keep normal tracing independent.


def record_delivery(cfg, session, roots):
    """After flush, give the CLI the actual SDK-generated IDs to verify via GET."""
    try:
        active = _active(cfg)
        if not active:
            return
        path, attempt = active
        bound = json.loads(path.with_suffix(".turn").read_text())
        if (session != bound["session"] or bound["submittedAt"] < attempt["armedAt"]
                or (attempt.get("session") and session != attempt["session"])):
            return
        root = roots.get(bound["turn"])
        if not root:
            return
        _write_once(path.with_suffix(".receipt"), {
            "attempt": attempt["attempt"], "client": attempt["client"], "session": session,
            "turn": bound["turn"], "trace": root[0], "root": root[1], "sentAt": _now(),
        })
    except (OSError, KeyError, ValueError, TypeError):
        pass
