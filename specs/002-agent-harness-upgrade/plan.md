# Implementation Plan: Agent Harness Upgrade

**Branch**: `002-agent-harness-upgrade` | **Date**: 2026-12-02 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/002-agent-harness-upgrade/spec.md`

**Note**: This template is filled in by the `/speckit-plan` command. See `.specify/templates/plan-template.md` for the execution workflow.

## Summary

Add an "agent harness" layer on top of the existing discover → distill → replay pipeline
without changing any of its existing behavior, requirements, or tests: an MCP server exposing
exactly three tools so Claude Desktop/Claude Code can list, run, and inspect *approved*
workflows under the same safety checks as the CLI (EXT-1); pre-model redaction of the page
observation using the existing single `redact()` function (EXT-2); CLI-level support for
declaring typed, optionally-secret input parameters on a saved workflow (EXT-3); a model-free
reliability command that replays approved workflows across UI variations (EXT-4); and three
harness-internal strengthenings — a pluggable, priority-ordered hook chain around every action
that the existing policy/redaction/audit-log concerns are re-expressed through (EXT-5a),
crash-resumable discovery via an atomically-written, redacted checkpoint (EXT-5b), and a
step-sequence-scoring trajectory evaluator with a measured, honestly-reported before/after
baseline (EXT-5c). An optional, off-by-default OpenTelemetry/OTLP trace export (EXT-6) is
P3 and built last. No database, queue, or broker is introduced anywhere (Constitution IX); the
filesystem remains the only store.

## Technical Context

**Language/Version**: Python 3.11+ (unchanged)

**Primary Dependencies**: Unchanged core: `pydantic>=2`, `playwright`, `google-genai`,
`groq>=1.6.0`, `fastapi`, `uvicorn[standard]`, `jinja2`, `python-multipart`, `typer`, `rich`,
`pydantic-settings`, `structlog`, `pyyaml`. New, each justified in one sentence:
- `mcp` (official Model Context Protocol Python SDK, `FastMCP` high-level API) — EXT-1 requires
  a protocol-compliant stdio server Claude Desktop/Claude Code can launch directly, and the
  official SDK is the only option that doesn't mean hand-rolling JSON-RPC framing ourselves.
- `opentelemetry-sdk` + `opentelemetry-exporter-otlp` — EXT-6 only, as an **optional extra**
  (`cua[otel]`), installed and imported only when trace export is enabled, because OTLP is the
  one export format every mainstream external tracing tool (including Langfuse) already
  ingests, so one exporter satisfies FR-040 without picking a tool-specific SDK.

No other new third-party dependencies: EXT-2/3/4/5a/5b/5c are built entirely from existing
primitives (`redact()`, `authorize()`, the evidence writer, pydantic models, the filesystem).

**Storage**: Filesystem only (unchanged, Constitution IX) — new file shapes, no new storage
technology: `evidence/runs/<run_id>/checkpoint.json` (EXT-5b), `evidence/evals/` (EXT-4/EXT-5c
reports), and a new exclusive run-lock file (see research.md) alongside the existing
`capabilities/`, `evidence/runs/<run_id>/{log.jsonl,result.json,lease.json,intervention.json}`
layout.

**Testing**: `pytest` + `pytest-asyncio` (unchanged). New `eval` marker (excluded from the
default/fast run, per the user's explicit instruction) for the longer-running reliability and
trajectory commands. New `tests/contract/mcp/` suite using the MCP SDK's in-memory client
session (no subprocess, no network).

**Target Platform**: Unchanged — a single operator's local machine (macOS/Linux), driving a
local Playwright browser against either the local mock console or, for the MCP path, whatever
target an approved workflow already points at.

**Project Type**: Single project (CLI + two optional local FastAPI consoles + one optional
local stdio MCP server) — unchanged structural choice; no new top-level service/project
boundary.

**Performance Goals**: No new hard SLA (Constitution IX: this is not scaling infrastructure).
Informal expectation: `list_workflows`/`get_run_report` are filesystem reads only and should
return well under a second; `replay_workflow` costs exactly what `cua replay` already costs
for the same workflow.

**Constraints**: No model call reachable from `cua.mcp_server` for `replay_workflow` or
`get_run_report`, extending the existing determinism-boundary guarantee (Constitution II) to a
new entry point; secret values never accepted as MCP tool arguments or CLI literals, resolved
only from the environment; at most one browser-using run (CLI- or assistant-initiated) active
at a time, enforced across OS processes, not just within one.

**Scale/Scope**: Single operator, single live browser session at a time, filesystem-backed —
unchanged. Still explicitly not multi-tenant, not network-exposed, no subagents (spec
Assumptions, brief anti-goals).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Result |
|---|---|---|
| I. Typed Contracts at Every Boundary | Every new boundary (MCP tool I/O, `ToolCallHook` Protocol, `DiscoveryCheckpoint`, reliability/trajectory reports, trace export records) is a pydantic v2 model or `typing.Protocol`; `mypy --strict` gate unchanged. | PASS |
| II. Determinism Boundary Is Architectural | `cua.mcp_server`'s `replay_workflow`/`get_run_report` reach only `cua.replay`/`cua.artifact`/`cua.control`, never `cua.discovery` or an LLM SDK. `tests/boundary/test_determinism_boundary.py` is **extended** (not weakened) to scan `cua.mcp_server` with the same forbidden-prefix list. The reliability command imports only `cua.replay`/`cua.mock_target`. | PASS (new test obligation recorded in research.md, not a violation) |
| III. Seam-First Design | Hooks wrap actions already flowing through `SurfaceAdapter`; no surface-specific logic added. `harness/` has no knowledge of Playwright vs. desktop. | PASS |
| IV. One Choke Point Per Cross-Cutting Concern | The three built-in hooks are thin delegating wrappers around the existing `policy.authorize`, `evidence.redact`, and the existing audit-log writer — zero duplicate implementations. Pre-model redaction calls the same `redact()`, not a second redactor. | PASS |
| V. Secrets Never At Rest | `DiscoveryCheckpoint` passes through `redact()` before every write; MCP rejects secret-flagged parameters at the tool boundary; CLI `--bind` never accepts a literal for a secret input. | PASS |
| VI. Failures Classified, Never Conflated | `replay_workflow` returns the same three `ReplayResult` shapes plus two new, equally-typed outcomes (`busy`, `needs_human`) — never a bare exception across the MCP boundary. | PASS |
| VII. Test-Driven Where It Counts | `harness/hooks.py` (now carries the safety path), `discovery/checkpoint.py`'s resume logic, and the MCP contract tests are explicitly test-first, per the user's instruction and because a regression here is a safety regression. | PASS |
| VIII. Every Run Produces Evidence | MCP-initiated runs reuse the same `EvidenceWriter`/`log.jsonl`/`result.json` path, not a parallel one. Checkpointing adds a file; it does not replace the structured log. | PASS |
| IX. Appropriate Simplicity | No database/queue/broker. The cross-process run lock is a plain filesystem lock file, not new infrastructure (see research.md). OTel is an optional extra, loaded only when enabled. Every new dependency justified above in one sentence. | PASS |
| X. Every Decision Defensible, Every Cut Declared | Open design questions (run-lock mechanism, pre-model redaction's effect on target resolution, variant construction, offline trajectory mode) are resolved with stated rationale in research.md; any accepted residual limitation is called out there and will be carried into `/REPORT.md` Cuts when implemented. | PASS |
| XI. Ground Truth Is the Brief, Not the Spec | This plan touches zero rows of `docs/requirements-traceability.md` — every requirement here is tagged EXT-1..EXT-6 (EXT-5 split a/b/c), per the spec's own Scope note. `docs/assignment.md`/`docs/requirements-traceability.md` are not edited by this plan. | PASS |

No violations requiring Complexity Tracking.

**Post-Phase 1 re-check**: re-evaluated after `research.md`/`data-model.md`/`contracts/` were
written. No new violation surfaced — the two design questions that needed real resolution
(the cross-process run lock, and keeping pre-model redaction from corrupting live target
resolution) were resolved in research.md §2 and §3 without introducing any new infrastructure,
second implementation of an existing concern, or weakened boundary test. Gate still PASSES.

## Traceability Gate

*GATE (Constitution Principle XI): Re-read `docs/requirements-traceability.md` before
Phase 0 research and again before Phase 1 sign-off. Every capability this plan commits
to MUST map to at least one requirement ID (R\*, N\*, D\*) from that table; where this
plan would conflict with `docs/assignment.pdf` / `docs/assignment.md`, the brief wins and
this plan is corrected, not the other way around. This phase is not complete while a
requirement row it claims is unevidenced — cite the file/module that will satisfy each
row touched by this plan.*

Re-read at the start of this plan and again at Phase 1 sign-off below. **This plan touches no
`R*`/`N*`/`D*` row in that table** — every capability here maps only to an extension ID
(`EXT-1` through `EXT-6`, with `EXT-5` split into `EXT-5a`/`EXT-5b`/`EXT-5c`) declared in
`spec.md`'s Scope note, consistent with the Groq-LLM-provider-fallback precedent already
recorded in `/REPORT.md` Cuts ("a deliberate, beyond-assignment-scope addition — maps to no
requirement ID, never folded into the traceability table as if required"). No row's Status or
"Where satisfied" evidence is modified by this plan; no row is thinned, merged, or
reinterpreted. `docs/assignment.pdf`/`docs/assignment.md`/`docs/requirements-traceability.md`
remain untouched read-only inputs. EXT-1..EXT-6 will be added to `/REPORT.md` as declared
extensions at implementation time (mirroring the Groq-fallback Cuts entry), not during planning,
since `/REPORT.md` records what was actually built, not what is planned.

## Project Structure

### Documentation (this feature)

```text
specs/002-agent-harness-upgrade/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── data-model.md        # Phase 1 output (/speckit-plan command)
├── quickstart.md        # Phase 1 output (/speckit-plan command)
├── contracts/           # Phase 1 output (/speckit-plan command)
│   ├── mcp-tools.md
│   └── cli-additions.md
└── tasks.md             # Phase 2 output (/speckit-tasks command - NOT created by /speckit-plan)
```

### Source Code (repository root)

Single project (Option 1) — extends the existing `src/cua` tree; no new top-level
project/service boundary (Constitution IX).

```text
src/cua/
├── mcp_server/                 # EXT-1 — new package
│   ├── __init__.py
│   ├── server.py               # FastMCP app construction, `cua mcp-serve` entry point
│   ├── tools.py                # list_workflows / replay_workflow / get_run_report
│   └── models.py                # pydantic I/O models for the three tools
├── harness/                    # EXT-5a — new package
│   ├── __init__.py
│   └── hooks.py                 # ToolCallHook Protocol, HookChain, built-in hook wrappers
├── control/
│   └── run_lock.py              # NEW — cross-process single-browser-session lock (EXT-1, FR-011)
├── discovery/
│   ├── loop.py                  # MODIFIED — pre-model redaction call site; hook-chain wiring
│   └── checkpoint.py            # NEW — EXT-5b: DiscoveryCheckpoint model + save/load/resume
├── replay/
│   └── executor.py              # MODIFIED — hook-chain wiring (EXT-5a), no behavior change
├── artifact/
│   └── distill.py                # MODIFIED — CLI-driven parameter bindings surfaced (EXT-3)
├── evals/                      # EXT-4, EXT-5c — new package
│   ├── __init__.py
│   ├── reliability.py
│   └── trajectory.py
├── evidence/
│   └── redact.py                 # MODIFIED — model-facing redaction helper (EXT-2), still one redact()
├── observability/              # EXT-6 — new package, optional extra
│   ├── __init__.py
│   └── otel_export.py
└── cli/
    └── main.py                   # MODIFIED — `mcp-serve`, `discover --resume`, `replay --bind`/
                                   # `--bindings-file`, `eval reliability`, `eval trajectory`

tests/
├── contract/
│   └── mcp/                     # NEW — in-memory MCP client session contract tests (EXT-1)
├── unit/
│   ├── test_harness_hooks.py            # NEW (EXT-5a, test-first)
│   ├── test_discovery_checkpoint.py     # NEW (EXT-5b)
│   ├── test_pre_model_redaction.py      # NEW (EXT-2)
│   ├── test_parameter_bindings_cli.py   # NEW (EXT-3)
│   ├── test_reliability_report.py       # NEW (EXT-4)
│   ├── test_trajectory_scoring.py       # NEW (EXT-5c)
│   └── test_run_lock.py                 # NEW (EXT-1/FR-011)
├── integration/
│   ├── test_discovery_crash_resume.py   # NEW (EXT-5b)
│   └── test_reliability_against_variants.py  # NEW (EXT-4)
├── eval/                        # NEW — marked `eval`, excluded from the fast suite by default
│   └── test_trajectory_baseline.py
└── boundary/
    └── test_determinism_boundary.py     # MODIFIED — also scans `cua.mcp_server`
```

**Structure Decision**: Extends the existing single-project `src/cua` layout with four new
leaf packages (`mcp_server/`, `harness/`, `evals/`, `observability/`) and one new module in an
existing package (`control/run_lock.py`); every other change is additive to an existing module.
No new service process beyond the two the project already has an established pattern for
(`cua serve-mock`, `cua serve-console`) — `cua mcp-serve` follows the identical "one more Typer
command that runs a long-lived local process" shape.

## Complexity Tracking

> **Fill ONLY if Constitution Check has violations that must be justified**

No violations. (Table intentionally omitted — every new dependency and module is justified
inline above and in research.md; none require a Complexity Tracking exception.)
