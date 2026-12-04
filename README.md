# Computer-Use Automation for Legacy Back-Office Applications

An LLM discovers how to accomplish a goal by driving a live legacy UI. The successful run is
distilled into a typed, versioned, human-reviewable **capability artifact** — a contract an AI
agent can invoke on demand. Thereafter, the capability replays **deterministically**, with no
model in the decision loop, resolving each target through a ranked, multi-signal locator
ladder, verifying every checkpoint, and returning a structured result that always distinguishes
success, a known business outcome, or a hard failure.

The through-line: the model discovers, the artifact becomes a reusable capability, and
deterministic replay is how an AI agent invokes it in production.

See `/REPORT.md` for the architecture writeup and `docs/requirements-traceability.md` for the
full requirement-by-requirement evidence trail.

## Setup

Prerequisites: Python 3.11+, [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
uv run playwright install chromium   # one-time browser download
```

### Configuration

Copy `.env.example` to `.env` and fill in real values:

```bash
cp .env.example .env
```

| Variable | Required for | Notes |
|---|---|---|
| `GEMINI_API_KEY` | `cua discover` only | Every other command — `replay`, `serve-mock`, `serve-console`, `capabilities list/show/approve`, `evidence show` — runs with **no network and no model access** (Constitution Principle II, enforced by a static import-boundary test: `replay/` can never import `discovery/` or any LLM provider SDK). |
| `GROQ_API_KEY` | optional, `cua discover` only | Beyond assignment scope, maps to no requirement ID (see `research.md` "LLM provider fallback"). If set, a genuine Gemini provider-level failure falls back to Groq (`openai/gpt-oss-120b`) for the rest of that run. Absent, `cua discover` behaves exactly as it does with `GEMINI_API_KEY` alone. |
| `CUA_ALLOWLIST_CONFIG_PATH` | everything | Path to the policy allowlist YAML. Defaults to `config/allowlist.yaml` (shipped, scoped to the bundled mock console) if unset. |

No real credentials, no real personal data, anywhere in this repository — the target
application is a self-contained, synthetic mock (`src/cua/mock_target/`).

## Running without any live external service

Everything except the discovery LLM call runs fully local and offline — two local FastAPI
processes, no external network calls:

```bash
uv run cua serve-mock --port 8000 &      # the mock legacy servicing console
uv run cua serve-console --port 8100 &   # the operator escalation/approval console
```

`cua replay`, `cua capabilities list/show/approve`, and `cua evidence show` all work with
`GEMINI_API_KEY` unset — that statement is not just asserted, it's mechanically enforced (see
`tests/boundary/test_determinism_boundary.py`) and demonstrated live in the demo path below.

## Demo path

The exact commands to run the agent on a goal, then replay the resulting artifact with zero
LLM calls (spec deliverable D2). Full walkthrough with expected output at each step, plus five
further steps (exceptional-state replay, human escalation, cross-institution reuse, evidence
inspection): `specs/001-computer-use-automation/quickstart.md`.

```bash
# 1. Serve the mock console
uv run cua serve-mock --port 8000 &

# 2. Genuine LLM-driven discovery — requires GEMINI_API_KEY
uv run cua discover \
  --goal "look up member 12345 and read their current savings balance" \
  --target-url http://localhost:8000/ \
  --name lookup-member-balance

# 3. Review and approve the artifact it produced
uv run cua capabilities show lookup-member-balance --version 1
uv run cua capabilities approve lookup-member-balance --version 1 --note "reviewed, looks correct"

# 4. Deterministic replay — no LLM call is reachable from this path
uv run cua replay lookup-member-balance --param member_id=12345
```

Step 4 succeeds identically whether or not `GEMINI_API_KEY` is set — try unsetting it in a
second shell before running step 4 to see the determinism boundary made observable, not just
claimed.

## Command reference

| Command | Purpose |
|---|---|
| `cua discover --goal ... --target-url ... [--name]` | Run an LLM-driven discovery goal; produces a draft capability artifact on success. |
| `cua capabilities list [--name] [--all-versions]` | List saved capabilities. |
| `cua capabilities show <name> [--version]` | Render one capability artifact for human review. |
| `cua capabilities approve <name> --version N [--note]` | The *only* path that moves an artifact `draft → approved`. |
| `cua replay <name> [--version] [--institution] --param key=value ...` | Deterministic replay, no LLM involved. Exit codes: `0` success, `2` business outcome, `1` hard failure. |
| `cua serve-mock [--institution variant_a\|variant_b] [--port] [--fault ...]` | Run the bundled mock legacy servicing console. |
| `cua serve-console [--port]` | Run the operator escalation/approval console. |
| `cua mcp-serve` | Run the assistant-facing MCP server over stdio — see "Connecting an AI assistant" below. |
| `cua evidence show <run-id>` | View a run's structured log and evidence. |
| `cua discover --resume RUN_ID` | Resume a crashed discovery run from its last checkpoint — see "Agent harness" below. |
| `cua discover ... --bind NAME=VALUE[:type[:secret]] \| --bindings-file PATH` | Declare typed input parameters (and, for a secret, the environment-variable name holding it) while saving a discovery run. |
| `cua eval trajectory --goal ... --target-url ... --runs N [--offline]` | Score discovery by its path (steps-to-goal, stop-reason distribution, wasted steps), not just whether it finished. |
| `cua eval reliability --workflow NAME ... --variation TOKEN ... [--repeats] [--threshold] [--out]` | Model-free: replay approved workflows across named UI variations; exit code doubles as a CI gate. |

Full contract: `specs/001-computer-use-automation/contracts/cli.md` (original system) and
`specs/002-agent-harness-upgrade/contracts/cli-additions.md`/`mcp-tools.md` (agent harness).

## Connecting an AI assistant (MCP)

`cua mcp-serve` exposes three tools — `list_workflows`, `replay_workflow`, `get_run_report` —
so Claude Desktop or Claude Code can replay **approved** workflows under exactly the same
safety checks as the CLI. It cannot discover new workflows, approve drafts, or change the
allowlist; draft workflows are invisible to it; secret-flagged inputs are refused if supplied
and are resolved from the environment instead. Full contract, including every error case:
`specs/002-agent-harness-upgrade/contracts/mcp-tools.md`.

**Claude Desktop** — add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "cua": {
      "command": "uv",
      "args": ["run", "cua", "mcp-serve"],
      "cwd": "/absolute/path/to/this/repository"
    }
  }
}
```

**Claude Code**:

```bash
claude mcp add cua -- uv run cua mcp-serve
```

(Run from this repository's root, or set `cwd` in the config above — `cua mcp-serve` resolves
`capabilities/`/`evidence/` relative to its working directory, same as every other `cua`
command.) No additional login or token is required beyond whatever already gates running
`cua` locally.

## Agent harness

Beyond the original discover → distill → replay system above, `specs/002-agent-harness-upgrade/`
adds an assistant-facing entry point, crash resilience, and two model-free evaluation tools —
each a deliberate, beyond-assignment-scope extension (`EXT-1` through `EXT-6`; see `/REPORT.md`
"Agent harness upgrade: declared extensions"), never folded into the original requirement
traceability table.

**Resume a killed discovery** (EXT-5b) — a discovery run checkpoints after every completed step
(`evidence/runs/<run-id>/checkpoint.json`, redacted, atomically written); killing the process
mid-run and resuming picks up from the last completed step instead of starting over:

```bash
uv run cua discover \
  --goal "look up member 12345 and read their current savings balance" \
  --target-url http://localhost:8000/ --name resume-demo &
DISCOVER_PID=$!
sleep 2 && kill -9 $DISCOVER_PID        # simulate a crash mid-run

uv run cua discover --resume discover-XXXXXXXX   # the run ID printed when the first command started
```

A live-state mismatch on resume (the page looks different than the checkpoint recorded) raises
a human-decision request through the operator console instead of guessing and proceeding.

**Measure reliability across UI variations, with no model** (EXT-4) — replay already-approved
workflows against named variations (an institution override, a `mock_target` fault, or both
combined as `institution:fault`), repeated N times each, as a CI-gateable command:

```bash
uv run cua eval reliability \
  --workflow lookup-member-balance --workflow lookup-member-checking \
  --variation variant_b --variation no_such_member \
  --repeats 3 --threshold 0.9
echo "exit code: $?"   # non-zero if (success + business_outcome) / total < threshold
```

**Score discovery by its path, not just its ending** (EXT-5c):

```bash
uv run cua eval trajectory \
  --goal "look up member 12345 and read their current savings balance" \
  --target-url http://localhost:8000/ --runs 10
```

Reports steps-to-goal median/p90, stop-reason distribution, goal-reached rate, and a
wasted-step count — JSON + Markdown under `evidence/evals/`. `--offline` substitutes a
deterministic scripted fake LLM for CI-cost-free scorer testing; never used to produce a report
cited as a baseline or comparison.

## Development

```bash
uv run mypy --strict     # strict type checking
uv run ruff check .      # lint
uv run ruff format .     # format
uv run pytest            # unit, integration, and boundary tests — no network/model access needed
```

## Project layout

```text
src/cua/
  surface/       perception/action seam (Constitution III) — SurfaceAdapter Protocol, PlaywrightAdapter
  artifact/      the capability artifact schema, filesystem store, per-institution override layer
  policy/        the allowlist choke point (authorize()) and risk classification
  evidence/      redaction (redact()) and the per-run evidence writer
  control/       escalation control-transfer (ControlLease, InterventionRequest) + the cross-process run lock
  discovery/     the LLM-driven observe-decide-act loop, checkpoint/resume, and distillation into an artifact
  replay/        the deterministic replay executor — imports neither discovery/ nor google.genai
  console/       the operator escalation/approval console (FastAPI + Jinja2 + HTMX)
  mock_target/   the self-contained mock legacy servicing console (two branded variants)
  harness/       the pluggable, priority-ordered hook chain (EXT-5a) wrapping every action
  mcp_server/    the assistant-facing MCP server (EXT-1) — list/replay/report, approved-only
  evals/         model-free reliability (EXT-4) and trajectory (EXT-5c) evaluation tools
  observability/ off-by-default, redacted OTLP trace export (EXT-6)
  cli/           the `cua` Typer CLI
```

See `specs/001-computer-use-automation/plan.md`/`data-model.md` for the original system's full
technical plan and every entity's shape, and `specs/002-agent-harness-upgrade/plan.md`/
`data-model.md` for the agent-harness upgrade's.
