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
| `GROQ_API_KEY` | optional, `cua discover` only | Beyond assignment scope, maps to no requirement ID (see `research.md` "LLM provider fallback"). If set, a genuine Gemini provider-level failure falls back to Groq (`meta-llama/llama-4-scout-17b-16e-instruct`) for the rest of that run. Absent, `cua discover` behaves exactly as it does with `GEMINI_API_KEY` alone. |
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
| `cua evidence show <run-id>` | View a run's structured log and evidence. |

Full contract: `specs/001-computer-use-automation/contracts/cli.md`.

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
  surface/     perception/action seam (Constitution III) — SurfaceAdapter Protocol, PlaywrightAdapter
  artifact/    the capability artifact schema, filesystem store, per-institution override layer
  policy/      the allowlist choke point (authorize()) and risk classification
  evidence/    redaction (redact()) and the per-run evidence writer
  control/     the escalation control-transfer state machine (ControlLease, InterventionRequest)
  discovery/   the LLM-driven observe-decide-act loop and distillation into an artifact
  replay/      the deterministic replay executor — imports neither discovery/ nor google.genai
  console/     the operator escalation/approval console (FastAPI + Jinja2 + HTMX)
  mock_target/ the self-contained mock legacy servicing console (two branded variants)
  cli/         the `cua` Typer CLI
```

See `specs/001-computer-use-automation/plan.md` for the full technical plan and
`specs/001-computer-use-automation/data-model.md` for every entity's shape.
