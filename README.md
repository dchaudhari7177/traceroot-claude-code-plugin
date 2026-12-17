# traceroot-claude-code-plugin

Observability plugin for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) that sends per-turn traces to [traceroot](https://traceroot.ai).

Each conversation turn becomes a trace in traceroot showing the LLM call, tool invocations, token usage, and any nested sub-agents — all grouped by session.

---

## Installation

### Plugin marketplace (recommended)

```bash
claude plugin marketplace add traceroot-ai/traceroot-claude-code-plugin
claude plugin install traceroot-observability@traceroot-claude-code-plugin
```

Or, from within Claude Code using the `/plugin` command:

```
/plugin marketplace add traceroot-ai/traceroot-claude-code-plugin
```

### Manual installation

Clone the repo and register the hook directory with Claude Code:

```bash
git clone https://github.com/traceroot-ai/traceroot-claude-code-plugin.git ~/.claude/plugins/traceroot
# then add the hooks path to your Claude Code config
```

---

## Configuration

Set the following environment variables (or add them to your shell profile):

| Variable | Required | Description |
|---|---|---|
| `TRACEROOT_API_KEY` | Yes | Your traceroot API key. Find it at [app.traceroot.ai](https://app.traceroot.ai) → Settings → API Keys. |
| `TRACEROOT_HOST_URL` | No | traceroot ingest endpoint. Defaults to the hosted service. Set this only when self-hosting. |

Example (add to `~/.zshrc` or `~/.bashrc`):

```bash
export TRACEROOT_API_KEY="tr-..."
# Optional: only needed for self-hosted deployments
# export TRACEROOT_HOST_URL="https://your-traceroot.example.com"
```

Restart Claude Code (or open a new terminal session) after setting the variables.

---

## Trace a test suite

When a test harness runs `claude -p` once per test, two optional variables label each run's traces so you can find them in traceroot:

| Variable | Description |
|---|---|
| `TRACEROOT_TRACE_NAME` | Trace name, in place of the default `Claude Code Turn`. Whitespace is trimmed and the name is capped at 200 characters; an empty value keeps the default. |
| `TRACEROOT_TRACE_METADATA` | A JSON object stored as the trace's metadata. Use flat string values (`"suite": "smoke"`) so you can filter the Traces list by key. Invalid JSON, a non-object value, or a value over 20,000 characters once compacted is ignored, and the trace is still sent. |

```bash
TRACEROOT_TRACE_NAME=search_basic \
TRACEROOT_TRACE_METADATA='{"test":"search_basic","suite":"smoke"}' \
  claude -p "Find the search handler and explain how it ranks results"
```

These are plain environment variables, read on each run, not plugin options: set them on the command that starts Claude Code. They apply to every trace in that session, including its sub-agents' spans. Values are read by the `claude` process that sends each trace, so use a fresh session per test: an ask left unfinished in one run and resumed with `--resume` or `--continue` under different values is labeled with the later run's values.

Keep metadata values flat strings. Keys starting with `traceroot.` are reserved and can't be filtered on, and one number outside the 64-bit integer or float range makes the whole object unfilterable, so quote ids and nanosecond timestamps (`"run_id": "1734400000000000000"`).

traceroot does not store trace tags, so put labels such as the suite or the build in metadata keys instead. To record pass/fail, add a label to the trace through the public labels API once the test is graded. See [Trace a test suite](https://docs.traceroot.ai/integrations/claude-code#trace-a-test-suite) in the docs.
