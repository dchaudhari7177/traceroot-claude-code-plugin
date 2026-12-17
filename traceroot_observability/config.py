import json
import os
from dataclasses import dataclass

from .debug import debug_log

TRACE_NAME_MAX_CHARS = 200
# Cap on the serialized TRACEROOT_TRACE_METADATA value. Larger values are
# dropped whole rather than truncated, since truncation would break the JSON.
TRACE_METADATA_MAX_CHARS = 20000


def _env_opt(name: str) -> str:
    return os.environ.get(f"CLAUDE_PLUGIN_OPTION_{name}") or os.environ.get(name) or ""


@dataclass
class Config:
    api_key: str
    host_url: str
    max_chars: int


def _trace_name() -> str | None:
    """TRACEROOT_TRACE_NAME (plain env var): name for the root span, which
    traceroot shows as the trace name. Blank or unset -> None (default name)."""
    name = os.environ.get("TRACEROOT_TRACE_NAME", "").strip()
    return name[:TRACE_NAME_MAX_CHARS] or None


def _trace_metadata() -> str | None:
    """TRACEROOT_TRACE_METADATA (plain env var): a JSON object, returned as
    compact JSON. Anything else is ignored with one debug line."""
    raw = os.environ.get("TRACEROOT_TRACE_METADATA", "")
    if not raw.strip():
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        debug_log("TRACEROOT_TRACE_METADATA ignored: not valid JSON")
        return None
    if not isinstance(value, dict):
        debug_log("TRACEROOT_TRACE_METADATA ignored: not a JSON object")
        return None
    compact = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if len(compact) > TRACE_METADATA_MAX_CHARS:
        debug_log(
            f"TRACEROOT_TRACE_METADATA ignored: {len(compact)} chars"
            f" exceeds {TRACE_METADATA_MAX_CHARS}"
        )
        return None
    return compact


def load_config() -> Config:
    try:
        max_chars = int(_env_opt("TRACEROOT_PLUGIN_MAX_CHARS") or "20000")
    except ValueError:
        max_chars = 20000
    return Config(
        api_key=_env_opt("TRACEROOT_API_KEY"),
        host_url=_env_opt("TRACEROOT_HOST_URL") or "https://app.traceroot.ai",
        max_chars=max_chars,
    )


def load_trace_overrides() -> tuple[str | None, str | None]:
    """Per-run (trace_name, trace_metadata) from plain env vars.

    Read from os.environ directly, not as plugin options: a test harness sets
    them on each `claude -p` invocation.
    """
    return _trace_name(), _trace_metadata()
