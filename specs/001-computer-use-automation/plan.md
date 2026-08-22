# Implementation Plan: Computer-Use Automation for Legacy Back-Office Applications

**Branch**: `001-computer-use-automation` | **Date**: 2026-08-22 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/001-computer-use-automation/spec.md`

## Summary

An LLM-driven discovery loop (`discovery/`) drives a live mock legacy credit-union servicing
console (`mock_target/`, Playwright-automated via `surface/`) to accomplish a natural-language
goal, and distills the successful run into a typed, versioned, YAML-serialized capability
artifact (`artifact/`). A separate, LLM-free replay executor (`replay/`) re-runs that artifact
deterministically against typed parameters, resolving controls through a ranked multi-signal
locator ladder, verifying checkpoints, and returning a three-way-classified result (success /
named business outcome / hard failure). A single policy choke point (`policy/`) authorizes
every action in both paths against an allowlist and a risk classifier; a single redaction
function (`evidence/`) scrubs everything written to logs and artifacts. When either path gets
stuck, `control/` raises an intervention request, a minimal FastAPI+HTMX operator console lets
a human take the *same* live Playwright session, and hands it back through an explicit control
lease. Everything is exposed through one Typer CLI. The whole system is one Python 3.11+
package with no database, queue, or orchestration framework — the filesystem is the only store.

## Technical Context

**Language/Version**: Python 3.11+

**Primary Dependencies**: pydantic v2 (typed core, every boundary), playwright (Python,
Chromium headed — the one implemented surface adapter), anthropic (official SDK, called
through one internal client — `claude-sonnet-5` primary / `claude-opus-5` configurable),
fastapi + uvicorn (operator console and mock target app, server-rendered), jinja2 (templates
for both FastAPI apps; HTMX loaded from CDN in the console for polling, no JS build step),
typer + rich (CLI), pydantic-settings (config from `.env` / YAML, no secrets committed),
structlog (JSON Lines structured logging), pyyaml (artifact serialization — pulled in via
pydantic's YAML support path / direct use for artifact I/O)

**Storage**: Filesystem only — no database. Capability artifacts as YAML files (one file per
version) under a capabilities directory; per-run directories under a runs directory containing
a JSON Lines structured log, per-step screenshots (PNG) and observation snapshots (JSON), and
a result JSON. A committed JSON Schema (generated from the Pydantic artifact models) validates
artifact YAML. Institution override files are separate YAML documents merged over the base
artifact at load time.

**Testing**: pytest + pytest-asyncio. Unit tests (load-bearing, per Constitution Principle
VII): artifact schema round-trip, locator resolution ladder, policy engine, redactor,
outcome/recovery classifier, control-transfer state machine. Integration tests: full replays
against the local mock application covering every injected fault, requiring no network and no
model access. One import-boundary test walks `replay/`'s transitive import graph and fails the
build if the `anthropic` package or `discovery/` appears in it (Constitution Principle II).

**Target Platform**: Local developer machine / CI runner (Linux or macOS), single process,
headed Chromium via Playwright (a visible browser window is part of the demonstrated
human-takes-the-same-session escalation story, not a nice-to-have).

**Project Type**: Single Python project — one installable package (`src/cua/`) with three
runnable entry points (CLI, mock target app, operator console) sharing the same typed core.
Not a client/server split in the "web app" sense: the mock target app and operator console
are required test/demo surfaces called for by the spec (FR-043–FR-047, FR-041/FR-048), not a
frontend/backend architecture for the automation system itself.

**Performance Goals**: Not a load-bearing concern for this feature — this is a single-operator,
single-session demonstration system, not a production multi-tenant service (explicitly out of
scope, see spec Assumptions). No numeric throughput/latency target is set; the qualitative bar
is "a discovery run and a replay run each complete in well under the configured step budget
and timeout without the operator perceiving the system as hung."

**Constraints**: No LLM call may be reachable from `replay/` (Constitution Principle II,
enforced by an automated test, not just code review). No credential/token/full-PII value may
ever be written unredacted to any artifact, log, or evidence file (Constitution Principle V).
Every action in discovery and replay passes through exactly one `authorize()` call (Constitution
Principle IV). Headed-browser execution only for the implemented adapter (deliberate: proves
the human-takeover story is real, not simulated).

**Scale/Scope**: One concrete target application family, shipped as two branded variants
(spec FR-043–FR-046). One primary discovery goal demonstrated end to end with real LLM calls
(spec SC-001), replayed against both variants (spec SC-007). Multi-institution infrastructure
beyond the override layer and native desktop support are explicitly designed-for-not-built
(spec Assumptions; Constitution Principle IX).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Typed Contracts at Every Boundary | Every cross-module boundary is a named Pydantic v2 model or `typing.Protocol` (Observation, Action, TargetDescriptor, CapabilitySpec, StepSpec, Checkpoint, OutcomeSignature, RecoveryPolicy, ReplayRequest, ReplayResult, PolicyDecision, InterventionRequest, ControlLease); `mypy --strict` gates CI. | PASS |
| II. Determinism Boundary Is Architectural | `replay/` never imports `discovery/` or `anthropic`; enforced by an import-graph test plus a runtime zero-model-calls guard during replay. | PASS |
| III. Seam-First Design | `surface/` defines one `SurfaceAdapter` Protocol; Playwright is the only implemented adapter; a second, documented-but-unimplemented desktop adapter class proves the seam holds without building desktop support. | PASS |
| IV. One Choke Point Per Cross-Cutting Concern | One `authorize()` call wraps the surface adapter for both discovery and replay; one `redact()` function runs inside the structlog processor chain and inside artifact/evidence writers. | PASS |
| V. Secrets/Regulated Data Never at Rest | Redaction applied before write, not as cleanup; artifacts reference secrets symbolically and resolve from environment variables at execution time. | PASS |
| VI. Failures Classified, Never Conflated | `ReplayResult` is a discriminated union of exactly three cases (success/business-outcome/hard-failure); no bare exceptions escape CLI entry points. | PASS |
| VII. Test-Driven, With Tests Where They Count | Failing tests are written first for: artifact schema, locator ladder, policy engine, redactor, outcome/recovery classifier, control-transfer state machine — tracked explicitly in tasks.md. | PASS (enforced at task ordering, verified at implementation) |
| VIII. Every Run Produces Evidence | Every discovery/replay/escalation run writes a JSON Lines structured log; every failure/escalation additionally captures a screenshot + observation snapshot. | PASS |
| IX. Appropriate Simplicity | No database, queue, ORM, migration tool, vector store, or orchestration framework anywhere in the dependency list; filesystem is the only store; the two extra FastAPI processes (mock target, operator console) are load-bearing required surfaces from the spec, not scaling infrastructure. | PASS |
| X. Every Decision Defensible, Every Cut Declared | Non-obvious choices (capability naming, approval workflow, versioning, dead-end detection) were already recorded in spec.md's Clarifications; technology-level decisions are recorded in research.md at plan time; stretch-goal boundary (capability catalog endpoints) is explicit and gated on core completion. | PASS |

No violations requiring the Complexity Tracking table.

## Project Structure

### Documentation (this feature)

```text
specs/001-computer-use-automation/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── data-model.md         # Phase 1 output (/speckit-plan command)
├── quickstart.md         # Phase 1 output (/speckit-plan command)
├── contracts/            # Phase 1 output (/speckit-plan command)
│   ├── cli.md
│   ├── capability-artifact.md
│   ├── operator-console.md
│   ├── mock-target-app.md
│   └── capability-catalog.md   # stretch goal, gated on core completion
└── tasks.md              # Phase 2 output (/speckit-tasks command - NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
src/cua/
├── surface/                # Seam-first perception+actuation (Constitution III)
│   ├── protocol.py          # SurfaceAdapter Protocol; Action union; Observation/ObservedElement models
│   ├── playwright_adapter.py  # The one implemented adapter (Chromium headed, a11y-first)
│   └── desktop_adapter.py     # Documented, unimplemented seam (typed stub, real class, not a TODO)
│
├── artifact/                # Capability artifact: schema, (de)serialization, versioning, overrides
│   ├── models.py             # CapabilitySpec, StepSpec, TargetDescriptor, Checkpoint,
│   │                         # OutcomeSignature, RecoveryPolicy, review-state enum
│   ├── store.py              # ArtifactStore Protocol + filesystem implementation
│   ├── schema_export.py      # Generates committed JSON Schema from the Pydantic models
│   └── override.py           # Institution override merge logic
│
├── policy/                  # One choke point: allowlist + risk classification + authorize()
│   ├── models.py             # PolicyDecision, allowlist config models
│   ├── engine.py              # authorize() — the single call surface/discovery/replay share
│   └── risk.py                 # safe/reversible vs risky/irreversible classifier
│
├── evidence/                 # One choke point: redaction + structured logging + evidence writer
│   ├── redact.py               # redact() — single function used by logging + artifact + evidence writers
│   ├── logging.py               # structlog configuration (JSON Lines to run dir + console render)
│   └── writer.py                 # per-run directory: log, screenshots, observation snapshots, result.json
│
├── control/                  # Session control-transfer state machine
│   ├── models.py               # ControlLease, Session
│   └── lease.py                 # acquire/release/transfer, enforced by surface adapter
│
├── discovery/                # ONLY package permitted to import the LLM client (Constitution II)
│   ├── llm_client.py           # Thin Anthropic SDK wrapper (single swap point)
│   ├── loop.py                  # observe → decide → act loop, stopping conditions
│   ├── distill.py                 # discovery run → CapabilitySpec artifact
│   └── prompts/                    # versioned prompt files, not inline strings
│       └── discovery_v1.md
│
├── replay/                   # Imports NONE of discovery/ or anthropic (Constitution II)
│   ├── executor.py             # deterministic step executor
│   ├── resolver.py               # locator ladder resolution (ranked signals, drift detection)
│   └── classify.py                # outcome/recovery/hard-failure classification
│
├── console/                  # Minimal operator console (FastAPI + Jinja2 + HTMX-from-CDN)
│   ├── app.py
│   └── templates/
│
├── mock_target/               # The surface under test — deliberately hostile legacy markup
│   ├── app.py                   # FastAPI + Jinja2, frameset/iframes, table layout, inline handlers
│   ├── faults.py                  # fault-injection toggle (query param + CLI flag)
│   ├── data.py                     # in-memory seed fixture, no real PII
│   └── templates/
│       ├── variant_a/               # institution 1 branding
│       └── variant_b/                # institution 2 branding (User Story 5)
│
├── cli/                       # Typer + Rich entry point
│   └── main.py                  # discover, capabilities (list/show/approve), replay, serve-mock,
│                                 # serve-console, evidence
│
└── config/
    └── settings.py               # pydantic-settings, .env.example, allowlist YAML loader

tests/
├── unit/                       # Load-bearing tests (Constitution VII), no network/model access
│   ├── test_artifact_schema.py
│   ├── test_locator_resolution.py
│   ├── test_policy_engine.py
│   ├── test_redactor.py
│   ├── test_outcome_classifier.py
│   └── test_control_state_machine.py
├── integration/                # Full replays against the local mock app, every injected fault
│   └── test_replay_faults.py
└── boundary/
    └── test_determinism_boundary.py   # import-graph test guarding Constitution II

evidence/                        # Committed run evidence (spec deliverable)
docs/                             # Existing ground-truth docs (untouched)
README.md / REPORT.md             # Existing deliverable roots (untouched paths)
```

**Structure Decision**: Single installable package (`src/cua/`) with clean sub-package
boundaries that mirror the constitution's choke points and the determinism boundary exactly:
`discovery/` is the only importer of the LLM client; `replay/` imports neither `discovery/`
nor the LLM client; `policy/` and `evidence/` are each imported by both `discovery/` and
`replay/` as their single choke point, never duplicated. `surface/`, `console/`, and
`mock_target/` are separate concerns kept out of `discovery/`/`replay/` so the recorded flow
never encodes surface-specific assumptions. `mock_target/` and `console/` are runnable as
their own uvicorn processes via the `cli/` entry point, but ship in the same package/repo —
no separate deployable service boundary, no orchestration.

## Complexity Tracking

*No Constitution Check violations — table intentionally empty.*
