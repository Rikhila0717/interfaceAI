# Phase 0 Research: Computer-Use Automation for Legacy Back-Office Applications

All technology choices below were specified directly by the plan input rather than left open;
this document exists to record the rationale and rejected alternatives per Constitution
Principle X ("every decision must be defensible"), so nothing here is a NEEDS CLARIFICATION —
it is a decision log.

## Surface automation: Playwright for Python (Chromium, headed)

- **Decision**: Playwright is the one implemented `SurfaceAdapter`. Chromium runs headed (not
  headless).
- **Rationale**: Playwright exposes a real accessibility-tree snapshot API (`page.accessibility`
  / the newer ARIA snapshot), which is what FR-004 requires perception to be built on primarily
  — this is not available at comparable fidelity from a plain requests/BeautifulSoup approach,
  and is exactly the kind of semantic representation that also has to work on non-semantic,
  test-id-free legacy markup (FR-044). Headed mode is a hard requirement of User Story 4: the
  spec requires the human to operate "the same live session," not a fresh one — a headless
  browser has no session a human could sit down at.
- **Alternatives considered**: Selenium (weaker native accessibility-tree API, heavier driver
  management); headless-only browsing (rejected — breaks the human-takeover story at its root).

## LLM layer: official `anthropic` Python SDK, one thin internal client

- **Decision**: A single internal `LLMClient` wraps the `anthropic` SDK; `claude-sonnet-5` is
  the default discovery model, `claude-opus-5` configurable for harder flows. Structured tool
  calling against the typed `Action` union replaces free-text action parsing.
- **Rationale**: A single wrapper is the "swappable at one point" requirement and also the only
  place the Constitution II import-boundary test needs to check for. Structured tool calling
  removes an entire class of parsing failures (regex-extracting an action from prose) and keeps
  the model's output typed from the moment it leaves the API call.
- **Alternatives considered**: Free-text completion + a parser (rejected — reintroduces an
  untyped boundary exactly where Constitution I forbids one); a provider-agnostic abstraction
  layer over multiple SDKs (rejected as premature — Constitution IX: no abstraction beyond what
  a requirement demands, and the requirement here is "provider swappable at one point," which a
  single internal Protocol-shaped client already satisfies without a multi-provider framework).

## Persistence: filesystem + YAML, no database

- **Decision**: Capability artifacts are YAML files (one per version) validated against a
  committed JSON Schema generated from the Pydantic models; runs write to per-run directories
  (JSON Lines log, screenshots, observation snapshots, result JSON); institution overrides are
  separate YAML documents merged at load time.
- **Rationale**: Directly required by Constitution IX and the spec's anti-goals (no database,
  no scaling infrastructure). YAML is human-reviewable in a way JSON isn't as comfortably (FR-015
  requires a human reviewer to read and understand an artifact), while the generated JSON Schema
  still gives a calling agent a machine-checkable contract.
- **Alternatives considered**: SQLite (rejected — no requirement needs query/transaction
  semantics; every access pattern here is "load one artifact by name+version" or "list a
  directory," which the filesystem already does); JSON-only artifacts (rejected — worse for
  the human-reviewability requirement, no material typing benefit over YAML since validation
  comes from the Pydantic model either way).

## Policy engine: hand-rolled, no external rules library

- **Decision**: `policy/engine.py` implements `authorize()` directly against a Pydantic-modeled
  allowlist (URL patterns + permitted action types) loaded via pydantic-settings from YAML, plus
  a risk classifier keyed off accessibility-tree control semantics.
- **Rationale**: The full rule surface is "does this destination+action pair match an allowlist
  entry" and "is this action safe/reversible or risky/irreversible" — both are small, static,
  and don't need a general rules engine's expressiveness. Constitution IX requires justifying
  every dependency in one sentence; an external policy/rules library (e.g., OPA) has no
  sentence-length justification here.
- **Alternatives considered**: Open Policy Agent / Rego (rejected — adds a sidecar/process
  dependency for a rule surface this small); a generic rule-engine package (rejected — same
  reasoning, plus it would obscure rather than clarify the single `authorize()` choke point
  Constitution IV requires).

## Operator console: FastAPI + Uvicorn + Jinja2 + HTMX-from-CDN

- **Decision**: Two or three server-rendered pages, no frontend build step; HTMX loaded from a
  CDN `<script>` tag handles polling for intervention updates.
- **Rationale**: The spec explicitly scopes this down to "a minimal but genuinely working
  operator surface" (not full real-time co-browsing). Server-rendered HTML plus HTMX polling is
  the smallest thing that is still a real, working control-transfer mechanism (not a stub) —
  it satisfies Constitution III's "real, typed seam with a working in-repo implementation."
- **Alternatives considered**: A React/Vue SPA (rejected — adds a frontend build pipeline and a
  bundler dependency for three pages, directly contradicts "no separate frontend build step" and
  Constitution IX); raw WebSocket co-browsing/pixel proxying (rejected — spec explicitly marks
  full real-time co-browsing out of scope, and it would require streaming infrastructure with no
  requirement backing it).

## Mock target application: FastAPI + Jinja2, deliberately hostile markup

- **Decision**: A second, separate small FastAPI+Jinja2 app renders the legacy servicing
  console using frameset/nested iframes, table-based layout, inline `onclick` handlers, no
  `data-testid` attributes, and duplicated non-unique names; fault injection is a session-scoped
  toggle settable by query parameter and CLI flag; the second institution variant reuses the same
  routes with a different Jinja2 template set. Seed data is an in-memory fixture.
- **Rationale**: FR-043–FR-047 require exactly this shape of surface and this exact set of
  injectable faults; FastAPI+Jinja2 is the same minimal, no-build-step stack already used for
  the operator console, so it adds no new category of dependency — it reuses one.
- **Alternatives considered**: A static-file mock (rejected — can't produce session-scoped
  fault injection or a login/expired-session redirect); a headless mock with hand-authored HTML
  fixtures only (rejected — doesn't naturally support the multi-step stateful flow: search →
  detail → sub-account form → confirmation).

## CLI: Typer + Rich

- **Decision**: One Typer app with Rich-rendered output; commands for `discover`, `capabilities
  list/show/approve`, `replay`, `serve-mock`, `serve-console`, `evidence show`.
- **Rationale**: Typer gives typed CLI argument parsing consistent with the rest of the typed
  core (Constitution I) with minimal boilerplate; Rich gives readable table/tree output for
  capability listings and replay results without a separate templating concern.
- **Alternatives considered**: `argparse` directly (rejected — no automatic typed-argument
  validation, more boilerplate for the same result); `click` directly (Typer is a typed layer
  over click and was explicitly specified).

## Environment/dependency management: uv

- **Decision**: `uv` manages the virtual environment and lockfile.
- **Rationale**: Already present in the environment; single-tool install+lock+run, no separate
  requirements-compilation step.
- **Alternatives considered**: `pip` + `pip-tools` (more moving parts for the same guarantee);
  `poetry` (heavier, and not what was specified).

## Logging: structlog, JSON Lines

- **Decision**: structlog configured to emit JSON Lines into each run's evidence directory and
  human-rendered output to the console, with `redact()` wired into the processor chain.
- **Rationale**: JSON Lines is directly appendable per-step without rewriting the whole file,
  and is what FR-032 asks for ("structured, machine-readable log"); running redaction inside the
  processor chain means it is structurally impossible to log a step without it passing through
  redaction first — this is what Constitution V's "redact before write, never as cleanup"
  requires architecturally, not just by convention.
- **Alternatives considered**: Plain `logging` module with a JSON formatter (rejected —
  structlog's processor-chain model is what makes "redaction runs before every write" a
  structural guarantee rather than a per-call-site discipline).

## Testing: pytest + pytest-asyncio

- **Decision**: pytest as the runner; pytest-asyncio for the async Playwright/FastAPI code
  paths; the six load-bearing unit-test targets from Constitution VII, integration tests against
  the local mock app for every injected fault, and one import-boundary test.
- **Rationale**: Directly specified by Constitution VII; pytest-asyncio is the standard adapter
  for testing `async def` code under pytest, needed because Playwright's Python API and FastAPI
  routes are async.
- **Alternatives considered**: `unittest` (more boilerplate, weaker fixture/parametrization
  ergonomics for the fault-matrix integration tests); `trio`-based async testing (no reason to
  diverge from asyncio, which Playwright/FastAPI already use).
