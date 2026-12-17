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


def _utf8_safe(s: str) -> str:
    """Replace lone surrogates (os.environ decodes invalid UTF-8 bytes into
    them on POSIX) so the value can be encoded for export."""
    return s.encode("utf-8", "replace").decode("utf-8")


def _trace_name() -> str | None:
    """TRACEROOT_TRACE_NAME (plain env var): name for the root span, which
    traceroot shows as the trace name. Blank or unset -> None (default name)."""
    name = _utf8_safe(os.environ.get("TRACEROOT_TRACE_NAME", "")).strip()
    return name[:TRACE_NAME_MAX_CHARS].rstrip() or None


def _trace_metadata() -> str | None:
    """TRACEROOT_TRACE_METADATA (plain env var): a JSON object, returned as
    compact JSON. Anything else is ignored with one debug line."""
    raw = os.environ.get("TRACEROOT_TRACE_METADATA", "")
    if not raw.strip():
        return None
    try:
        value = json.loads(raw)
    except Exception:  # ValueError, or RecursionError on deep nesting
        debug_log("TRACEROOT_TRACE_METADATA ignored: not valid JSON")
        return None
    if not isinstance(value, dict):
        debug_log("TRACEROOT_TRACE_METADATA ignored: not a JSON object")
        return None
    try:
        compact = json.dumps(
            value, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
    except Exception:  # NaN/Infinity have no JSON form
        debug_log("TRACEROOT_TRACE_METADATA ignored: not serializable as JSON")
        return None
    compact = _utf8_safe(compact)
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

    Never raises: a problem with either value drops that value, never the trace.
    """
    try:
        name = _trace_name()
    except Exception:
        debug_log("TRACEROOT_TRACE_NAME ignored: could not be read")
        name = None
    try:
        metadata = _trace_metadata()
    except Exception:
        debug_log("TRACEROOT_TRACE_METADATA ignored: could not be read")
        metadata = None
    return name, metadata
