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

**Primary Dependencies**: pydantic v2 (typed core, every boundary — [R2.1, R2.4, R2.5, R2.6]),
playwright (Python, Chromium headed — the one implemented surface adapter — [R1.4, R1.5, R7.1]),
google-genai (official unified Google Gen AI SDK, called through one internal client —
`gemini-flash-latest` primary / `gemini-flash-lite-latest` configurable — [R1.2]), the Groq
Python SDK (or `openai` pointed at Groq's base URL — one thin internal client,
`openai/gpt-oss-120b`, active only when `GROQ_API_KEY` is set — a
fallback provider for operational resilience; maps to no requirement ID, see research.md
"LLM provider fallback"), fastapi + uvicorn (operator console and mock target
app, server-rendered — [R6.1–R6.7, R4.4] for the console; [R1.5, N2] for the mock app),
jinja2 (templates for both FastAPI apps; HTMX loaded from CDN in the console for polling, no
JS build step — [R6.3]), typer + rich (CLI — [R1.1, R2.7]), pydantic-settings (config from
`.env` / YAML, no secrets committed — [R4.1, R4.4, N2]), structlog (JSON Lines structured
logging — [R5.1]), pyyaml (artifact serialization — pulled in via pydantic's YAML support
path / direct use for artifact I/O — [R2.1, R2.7])

**Storage**: Filesystem only — no database. Capability artifacts as YAML files (one file per
version) under a capabilities directory [R2.1, R2.7]; per-run directories under a runs
directory containing a JSON Lines structured log, per-step screenshots (PNG) and observation
snapshots (JSON), and a result JSON [R5.1, R5.2, N1, D4, D5, D6, D7]. A committed JSON Schema
(generated from the Pydantic artifact models) validates artifact YAML [R2.7]. Institution
override files are separate YAML documents merged over the base artifact at load time [R7.2].

**Testing**: pytest + pytest-asyncio. Unit tests (load-bearing, per Constitution Principle
VII): artifact schema round-trip [R2.1–R2.8], locator resolution ladder [R3.2], policy engine
[R4.1–R4.3], redactor [R4.4], outcome/recovery classifier [R3.5–R3.8], control-transfer state
machine [R6.3, R6.7]. Integration tests: full replays against the local mock application
covering every injected fault, requiring no network and no model access [R3.1, N1]. One
import-boundary test walks `replay/`'s transitive import graph and fails the build if
`discovery/` or any LLM provider SDK (`google.genai`, and the Groq/OpenAI-compatible client
once added) appears in it (Constitution Principle II, amended v1.2.0 to generalize beyond one
named SDK; supports [R3.1]).

**Target Platform**: Local developer machine / CI runner (Linux or macOS), single process,
headed Chromium via Playwright (a visible browser window is part of the demonstrated
human-takes-the-same-session escalation story, not a nice-to-have) [R6.3].

**Project Type**: Single Python project — one installable package (`src/cua/`) with three
runnable entry points (CLI, mock target app, operator console) sharing the same typed core.
Not a client/server split in the "web app" sense: the mock target app and operator console
are required test/demo surfaces called for by the spec (FR-043–FR-047, FR-041/FR-048) — the
mock app satisfies [R1.5, N2] and the console satisfies [R6.1–R6.7] — not a frontend/backend
architecture for the automation system itself.

**Performance Goals**: Not a load-bearing concern for this feature — this is a single-operator,
single-session demonstration system, not a production multi-tenant service (explicitly out of
scope, see spec Assumptions). No numeric throughput/latency target is set; the qualitative bar
is "a discovery run and a replay run each complete in well under the configured step budget
and timeout without the operator perceiving the system as hung." [R1.3]

**Constraints**: No LLM call may be reachable from `replay/` (Constitution Principle II,
enforced by an automated test, not just code review) [R3.1]. No credential/token/full-PII value
may ever be written unredacted to any artifact, log, or evidence file (Constitution Principle V)
[R4.4, N2]. Every action in discovery and replay passes through exactly one `authorize()` call
(Constitution Principle IV) [R4.1, R4.2]. Headed-browser execution only for the implemented
adapter (deliberate: proves the human-takeover story is real, not simulated) [R6.3].

**Scale/Scope**: One concrete target application family, shipped as two branded variants
(spec FR-043–FR-046) [R7.2, N2]. One primary discovery goal demonstrated end to end with real
LLM calls (spec SC-001) [N1], replayed against both variants (spec SC-007) [R7.2]. Multi-
institution infrastructure beyond the override layer and native desktop support are explicitly
designed-for-not-built (spec Assumptions; Constitution Principle IX) [R7.1].

**Requirement IDs not resolvable to a Technical Context line item**: D1, D2, D3, D8 — these are
delivery/documentation and repository-hosting requirements with no corresponding dependency or
technical constraint; see the Traceability Gate below for where they are covered instead.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Typed Contracts at Every Boundary | Every cross-module boundary is a named Pydantic v2 model or `typing.Protocol` (Observation, Action, TargetDescriptor, CapabilitySpec, StepSpec, Checkpoint, OutcomeSignature, RecoveryPolicy, ReplayRequest, ReplayResult, PolicyDecision, InterventionRequest, ControlLease); `mypy --strict` gates CI. | PASS |
| II. Determinism Boundary Is Architectural | `replay/` never imports `discovery/` or any LLM provider SDK (`google.genai`, and the Groq/OpenAI-compatible client used by the fallback); enforced by an import-graph test against the full forbidden-SDK list plus a runtime zero-model-calls guard during replay. | PASS |
| III. Seam-First Design | `surface/` defines one `SurfaceAdapter` Protocol; Playwright is the only implemented adapter; a second, documented-but-unimplemented desktop adapter class proves the seam holds without building desktop support. | PASS |
| IV. One Choke Point Per Cross-Cutting Concern | One `authorize()` call wraps the surface adapter for both discovery and replay; one `redact()` function runs inside the structlog processor chain and inside artifact/evidence writers. | PASS |
| V. Secrets/Regulated Data Never at Rest | Redaction applied before write, not as cleanup; artifacts reference secrets symbolically and resolve from environment variables at execution time. | PASS |
| VI. Failures Classified, Never Conflated | `ReplayResult` is a discriminated union of exactly three cases (success/business-outcome/hard-failure); no bare exceptions escape CLI entry points. | PASS |
| VII. Test-Driven, With Tests Where They Count | Failing tests are written first for: artifact schema, locator ladder, policy engine, redactor, outcome/recovery classifier, control-transfer state machine — tracked explicitly in tasks.md. | PASS (enforced at task ordering, verified at implementation) |
| VIII. Every Run Produces Evidence | Every discovery/replay/escalation run writes a JSON Lines structured log; every failure/escalation additionally captures a screenshot + observation snapshot. | PASS |
| IX. Appropriate Simplicity | No database, queue, ORM, migration tool, vector store, or orchestration framework anywhere in the dependency list; filesystem is the only store; the two extra FastAPI processes (mock target, operator console) are load-bearing required surfaces from the spec, not scaling infrastructure. | PASS |
| X. Every Decision Defensible, Every Cut Declared | Non-obvious choices (capability naming, approval workflow, versioning, dead-end detection) were already recorded in spec.md's Clarifications; technology-level decisions are recorded in research.md at plan time; stretch-goal boundary (capability catalog endpoints) is explicit and gated on core completion. | PASS |

No violations requiring the Complexity Tracking table.

## Traceability Gate

*GATE (Constitution Principle XI): Re-read `docs/requirements-traceability.md` before
Phase 0 research and again before Phase 1 sign-off. Every capability this plan commits to
MUST map to at least one requirement ID (R\*, N\*, D\*) from that table; where this plan
would conflict with `docs/assignment.pdf` / `docs/assignment.md`, the brief wins and this
plan is corrected, not the other way around. This phase is not complete while a requirement
row it claims is unevidenced — cite the file/module that will satisfy each row touched by
this plan.*

Retroactive pass added 2026-08-22 to bring this plan (which predates the Traceability Gate
section of `.specify/templates/plan-template.md`) into compliance. Every ID from
`docs/requirements-traceability.md` is listed below against the plan element that covers it.
Full detail lives inline as `[R#.#]`/`[N#]`/`[D#]` tags in Technical Context and Project
Structure above, and in `contracts/*.md`; this table is the single roll-up.

| ID | Covered by |
|---|---|
| R1.1 | `cli/main.py` (`discover` command); `contracts/cli.md` (`cua discover --goal --target-url`) |
| R1.2 | `discovery/llm_client.py`, `discovery/loop.py`, `discovery/prompts/`. (`discovery/groq_client.py`, `discovery/fallback_client.py`, `discovery/target_resolution.py` are an additional resilience layer over this same requirement — a fallback provider for when Gemini is unavailable — not something R1.2 itself requires; they map to no separate ID. See research.md "LLM provider fallback.") |
| R1.3 | `discovery/loop.py` (stopping conditions); Technical Context → Performance Goals |
| R1.4 | `surface/protocol.py`, `surface/playwright_adapter.py`, `discovery/loop.py` |
| R1.5 | `surface/playwright_adapter.py` (a11y-first); `mock_target/app.py` (hostile markup it must work against) |
| R2.1 | `artifact/models.py`, `artifact/store.py`; Technical Context → Storage |
| R2.2 | `artifact/models.py` (`StepSpec`); `contracts/capability-artifact.md` (`steps:`) |
| R2.3 | `artifact/models.py` (`TargetDescriptor`); `contracts/capability-artifact.md` (`signals:`, `robustness_rank`) |
| R2.4 | `artifact/models.py`; `contracts/capability-artifact.md` (`input_parameters:`) |
| R2.5 | `artifact/models.py`; `contracts/capability-artifact.md` (`outputs:`) |
| R2.6 | `artifact/models.py` (`Checkpoint`); `contracts/capability-artifact.md` (`checkpoint:`, `success_condition:`) |
| R2.7 | `artifact/store.py`, `artifact/schema_export.py`; `cli/main.py` (`capabilities show`/`approve`); `contracts/capability-artifact.md` |
| R2.8 | `discovery/distill.py` (discovery run → `CapabilitySpec`, decoupled from the raw transcript) |
| R3.1 | `replay/executor.py`; `tests/boundary/test_determinism_boundary.py`; Technical Context → Constraints |
| R3.2 | `replay/resolver.py`; `tests/unit/test_locator_resolution.py` |
| R3.3 | `replay/executor.py` (checkpoint verification before proceeding) |
| R3.4 | `replay/executor.py`; `contracts/cli.md` (`cua replay` output) |
| R3.5 | `replay/classify.py`; `contracts/mock-target-app.md` (fault → business-outcome mapping) |
| R3.6 | `replay/classify.py`; `artifact/models.py` (`RecoveryPolicy`) |
| R3.7 | `replay/classify.py` |
| R3.8 | `replay/classify.py`; `contracts/cli.md` (hard-failure exit code + message shape) |
| R4.1 | `policy/models.py`, `policy/engine.py`, `config/settings.py` (allowlist YAML) |
| R4.2 | `policy/engine.py` (`authorize()` single choke point) |
| R4.3 | `policy/risk.py` |
| R4.4 | `evidence/redact.py`; `config/settings.py` (secrets never committed) |
| R5.1 | `evidence/logging.py`; `discovery/loop.py` (reasoning capture) |
| R5.2 | `evidence/writer.py` |
| R6.1 | `discovery/loop.py` (dead-end detection) + `replay/classify.py` (unrecoverable condition) raise into `control/models.py` (`InterventionRequest`) |
| R6.2 | `control/models.py`; `contracts/operator-console.md` (`GET /interventions/{run_id}`) |
| R6.3 | `contracts/operator-console.md`; Technical Context → Target Platform (headed Chromium) |
| R6.4 | `control/lease.py`; `contracts/operator-console.md` (`POST /interventions/{run_id}/resume`) |
| R6.5 | `control/lease.py`, `evidence/writer.py`; `contracts/operator-console.md` (resume handler step 3) |
| R6.6 | `control/lease.py` (`human_note`); `contracts/operator-console.md` (note field) |
| R6.7 | `control/models.py` (`ControlLease.holder`); `control/lease.py` (enforcement) |
| R7.1 | `surface/protocol.py`, `surface/desktop_adapter.py`; Project Structure → Structure Decision paragraph |
| R7.2 | `artifact/override.py`, `replay/resolver.py` (drift detection); `contracts/capability-artifact.md` (institution override shape) |
| N1 | `discovery/` package (the only real-LLM path); `evidence/writer.py`; top-level `evidence/` dir |
| N2 | `mock_target/data.py`; `config/settings.py`; `contracts/mock-target-app.md` ("No real data") |
| N3 | `surface/desktop_adapter.py` (documented stub); `contracts/capability-catalog.md` (explicit stretch-goal boundary) |
| D1 | Top-level `README.md` (content authored in `tasks.md`/implementation, not this plan) |
| D2 | Top-level `README.md`; `quickstart.md` (demo commands already drafted there) |
| D3 | Top-level `REPORT.md` |
| D4 | Top-level `evidence/`; `evidence/writer.py` |
| D5 | Top-level `evidence/`; `discovery/loop.py` logging |
| D6 | Top-level `evidence/`; `replay/executor.py` logging |
| D7 | Top-level `evidence/`; `replay/classify.py`; `quickstart.md` step 5 |
| **D8** | **UNCOVERED by this plan.** Making the repository public is a one-time hosting/delivery action, not a code module — no component is invented to cover it. Track it as an explicit task in `tasks.md` (e.g., "confirm repository visibility is public before submission") rather than a source-tree artifact. |

**Gap summary**: 46 of 47 IDs map to at least one concrete plan element. D8 is the sole
uncovered ID, and is uncovered by nature (a repository-hosting action, not something a Python
package structure can express) rather than by omission — reported here per the Traceability
Gate rather than assigned an invented component.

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
├── surface/                # Seam-first perception+actuation (Constitution III) [R1.4, R1.5, R7.1]
│   ├── protocol.py          # SurfaceAdapter Protocol; Action union; Observation/ObservedElement models [R1.4, R1.5, R7.1]
│   ├── playwright_adapter.py  # The one implemented adapter (Chromium headed, a11y-first) [R1.4, R1.5]
│   └── desktop_adapter.py     # Documented, unimplemented seam (typed stub, real class, not a TODO) [R7.1, N3]
│
├── artifact/                # Capability artifact: schema, (de)serialization, versioning, overrides [R2.1, R2.7]
│   ├── models.py             # CapabilitySpec, StepSpec, TargetDescriptor, Checkpoint, [R2.2, R2.3, R2.4, R2.5, R2.6]
│   │                         # OutcomeSignature, RecoveryPolicy, review-state enum [R2.6, R3.5, R3.6, R2.7]
│   ├── store.py              # ArtifactStore Protocol + filesystem implementation [R2.1, R2.7]
│   ├── schema_export.py      # Generates committed JSON Schema from the Pydantic models [R2.7]
│   └── override.py           # Institution override merge logic [R7.2]
│
├── policy/                  # One choke point: allowlist + risk classification + authorize() [R4.1, R4.2, R4.3]
│   ├── models.py             # PolicyDecision, allowlist config models [R4.1]
│   ├── engine.py              # authorize() — the single call surface/discovery/replay share [R4.1, R4.2]
│   └── risk.py                 # safe/reversible vs risky/irreversible classifier [R4.3]
│
├── evidence/                 # One choke point: redaction + structured logging + evidence writer [R4.4, R5.1, R5.2]
│   ├── redact.py               # redact() — single function used by logging + artifact + evidence writers [R4.4, N2]
│   ├── logging.py               # structlog configuration (JSON Lines to run dir + console render) [R5.1]
│   └── writer.py                 # per-run directory: log, screenshots, observation snapshots, result.json [R5.1, R5.2, N1, D4, D5, D6, D7]
│
├── control/                  # Session control-transfer state machine [R6.1, R6.2, R6.3, R6.4, R6.5, R6.6, R6.7]
│   ├── models.py               # ControlLease, Session (incl. InterventionRequest per data-model.md) [R6.1, R6.2, R6.7]
│   └── lease.py                 # acquire/release/transfer, enforced by surface adapter [R6.3, R6.4, R6.5, R6.6, R6.7]
│
├── discovery/                # ONLY package permitted to import an LLM provider SDK (Constitution II) [R1.2]
│   ├── llm_client.py           # Thin google-genai SDK wrapper, the DiscoveryLLM Protocol [R1.2]
│   ├── groq_client.py            # Thin Groq/OpenAI-compatible SDK wrapper — fallback provider,
│   │                               # active only when GROQ_API_KEY is set; maps to no
│   │                               # requirement ID (beyond assignment scope, see research.md)
│   ├── fallback_client.py         # FallbackLLMClient — sticky per-run fallback orchestration,
│   │                               # itself a DiscoveryLLM; no requirement ID (see above)
│   ├── target_resolution.py       # element_ref -> TargetDescriptor reconstruction AND
│   │                               # serialize_inventory() (lossless-trimmed prompt payload),
│   │                               # shared by llm_client.py and groq_client.py so neither is
│   │                               # duplicated between the two provider clients
│   ├── loop.py                  # observe → decide → act loop, stopping conditions, bounded
│   │                               # history_summary (HISTORY_WINDOW) [R1.2, R1.3, R1.4, R5.1, N1]
│   ├── distill.py                 # discovery run → CapabilitySpec artifact [R2.1, R2.8]
│   └── prompts/                    # versioned prompt files, not inline strings [R1.2]
│       ├── discovery_v1.md          # Gemini system prompt
│       └── discovery_groq_v1.md      # Groq system prompt (single perform_action tool shape)
│
├── replay/                   # Imports NONE of discovery/ or any LLM provider SDK (Constitution II) [R3.1]
│   ├── executor.py             # deterministic step executor [R3.1, R3.3, R3.4]
│   ├── resolver.py               # locator ladder resolution (ranked signals, drift detection) [R3.2, R7.2]
│   └── classify.py                # outcome/recovery/hard-failure classification [R3.5, R3.6, R3.7, R3.8]
│
├── console/                  # Minimal operator console (FastAPI + Jinja2 + HTMX-from-CDN) [R6.1, R6.2, R6.3, R6.4, R6.5, R6.6, R6.7]
│   ├── app.py                   # [R6.1, R6.2, R6.3, R6.4, R6.5, R6.6, R6.7]
│   └── templates/
│
├── mock_target/               # The surface under test — deliberately hostile legacy markup [R1.5, N2]
│   ├── app.py                   # FastAPI + Jinja2, frameset/iframes, table layout, inline handlers [R1.5]
│   ├── faults.py                  # fault-injection toggle (query param + CLI flag) [R3.5, R3.6, R3.7]
│   ├── data.py                     # in-memory seed fixture, no real PII [N2]
│   └── templates/
│       ├── variant_a/               # institution 1 branding [R7.2]
│       └── variant_b/                # institution 2 branding (User Story 5) [R7.2]
│
├── cli/                       # Typer + Rich entry point [R1.1, R2.7]
│   └── main.py                  # discover, capabilities (list/show/approve), replay, serve-mock, [R1.1, R2.7]
│                                 # serve-console, evidence [R5.1, R5.2]
│
└── config/
    └── settings.py               # pydantic-settings, .env.example, allowlist YAML loader [R4.1, R4.4, N2]

tests/
├── unit/                       # Load-bearing tests (Constitution VII), no network/model access
│   ├── test_artifact_schema.py  # [R2.1–R2.8]
│   ├── test_locator_resolution.py  # [R3.2]
│   ├── test_policy_engine.py    # [R4.1, R4.2, R4.3]
│   ├── test_redactor.py         # [R4.4, N2]
│   ├── test_outcome_classifier.py  # [R3.5, R3.6, R3.7, R3.8]
│   └── test_control_state_machine.py  # [R6.3, R6.7]
├── integration/                # Full replays against the local mock app, every injected fault
│   └── test_replay_faults.py    # [R3.1, R3.5, R3.6, R3.7, N1]
└── boundary/
    └── test_determinism_boundary.py   # import-graph test guarding Constitution II [R3.1]

evidence/                        # Committed run evidence (spec deliverable) [N1, D4, D5, D6, D7]
docs/                             # Existing ground-truth docs (untouched)
README.md / REPORT.md             # Existing deliverable roots (untouched paths) [D1, D2, D3]
```

**Requirement ID not resolvable to any Source Code component**: D8 (public git repository) —
this is a repository-hosting/delivery action, not a code module; see the Traceability Gate
below, where it is reported as uncovered by design rather than assigned an invented component.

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
