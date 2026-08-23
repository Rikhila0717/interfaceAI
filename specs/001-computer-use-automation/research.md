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

## LLM layer: official `google-genai` Python SDK (Gemini), one thin internal client

- **Decision**: A single internal `LLMClient` wraps the `google-genai` SDK (the current unified
  Google Gen AI SDK); `gemini-flash-latest` is the default discovery model, `gemini-flash-lite-latest`
  configurable for cheaper runs — Google's own auto-updating aliases (see the 2026-08-23 log
  entry below for why: the originally-planned dated snapshots, `gemini-2.5-pro`/
  `gemini-2.5-flash`, are exactly the kind of ID this warning predicted would drift). Both
  model IDs are named constants in `discovery/llm_client.py` (`DEFAULT_MODEL`/`CHEAP_MODEL`),
  overridable via `--model`, so a model-list change never requires touching call sites.
  Structured tool calling against the typed `Action` union replaces free-text action parsing.
- **Rationale**: A single wrapper is the "swappable at one point" requirement and also the only
  place the Constitution II import-boundary test needs to check for. Structured tool calling
  removes an entire class of parsing failures (regex-extracting an action from prose) and keeps
  the model's output typed from the moment it leaves the API call.
- **Alternatives considered**: Free-text completion + a parser (rejected — reintroduces an
  untyped boundary exactly where Constitution I forbids one); a provider-agnostic abstraction
  layer over multiple SDKs (rejected as premature — Constitution IX: no abstraction beyond what
  a requirement demands, and the requirement here is "provider swappable at one point," which a
  single internal Protocol-shaped client already satisfies without a multi-provider framework).

### Action union → Gemini function declarations

Gemini function declarations use an OpenAPI-schema subset with limited support for
`anyOf`/discriminated-union parameter types, so a single function whose one parameter is the
full `Action` discriminated union does not map cleanly onto Gemini's function-calling schema
the way it would onto a provider with native union support.

- **Decision**: Expose one function declaration per action kind — `click`, `type`, `select`,
  `navigate`, `key_press`, `wait`, `read` — each with its own flat, non-union parameter schema
  (e.g. `click(target: TargetDescriptor)`, `type(target: TargetDescriptor, value: str)`,
  `navigate(url: str)`, `wait(wait_for: WaitCondition)`). `discovery/llm_client.py` receives
  whichever single function call Gemini emits per turn, and reconstructs and validates it into
  the one Pydantic `Action` model on our side (setting the `kind` discriminator from which
  function was called). The rest of the system — the discovery loop, the artifact distiller, the
  `Action` union itself — is completely unaware of this; `Action` is still the one type that
  crosses every internal boundary, per Constitution I.
- **Rationale**: This keeps the typed-contract boundary (Constitution I) entirely on our side of
  the API call, where we control it, rather than depending on a provider's schema dialect
  supporting our union shape. It also gives the model a slightly easier decision surface (pick
  one of seven well-named functions) than a single function with a polymorphic parameter would.
- **Alternatives considered**: A single `perform_action` function with a JSON-string parameter
  the model fills in freehand (rejected — reintroduces free-text parsing risk, defeating the
  reason structured tool calling was chosen at all); waiting for/relying on Gemini's `anyOf`
  support to mature (rejected — brittle to bet the typed boundary on a specific schema-dialect
  capability of one provider version; per-action-kind functions work today and are provider-
  agnostic in shape, so a future provider swap doesn't require re-deciding this).

### Multimodal grounding: screenshot + accessibility inventory in one request

- **Confirmation**: `google-genai` requests support mixed content parts in one call — the
  serialized accessibility-tree element inventory is sent as a text part and the PNG screenshot
  as an inline image part (or file-data part) in the same request, exactly mirroring the
  "accessibility-first, screenshot as supporting context" shape FR-004 already requires. No
  architecture change is needed for this swap: perception was never built against any vendor's
  dedicated "computer use" tool (e.g., a screen-coordinates-native tool type) — it was always
  accessibility-tree-first with the screenshot as a secondary grounding signal, which is exactly
  what transfers cleanly across providers.
- **Genuine advantage worth recording**: Gemini's context window is materially larger than
  typical alternatives, which matters directly here — a legacy page's full accessibility-tree
  element inventory (especially across a frameset with duplicated, non-unique field names, per
  FR-044) can be verbose to serialize in full rather than aggressively pruned. The larger window
  gives more headroom to send a fuller inventory per turn without truncation, which should
  reduce a real failure mode (the model missing a control because its serialized inventory was
  cut short) rather than just being a nice-to-have number.

### Provider decision log

**2026-08-22 — LLM provider switched from Anthropic Claude to Google Gemini.** Everything else
in this plan (package layout, requirement-ID annotations, Constitution Check, every other
technology choice) is unchanged; this was a single-point swap by design, which is the entire
point of the `LLMClient` wrapper and the Constitution II import-boundary test being written
against "the LLM client package" rather than a named vendor. Concretely: `anthropic` →
`google-genai`; `claude-sonnet-5`/`claude-opus-5` → `gemini-2.5-pro`/`gemini-2.5-flash`;
`ANTHROPIC_API_KEY` → `GEMINI_API_KEY`; the import-boundary test's forbidden-import check now
names `google.genai` instead of `anthropic`. This entry is citable from `/REPORT.md` §1
(Architecture) as the record of why/when the provider changed.

**2026-08-23 — model IDs re-pinned after the first real discovery run confirmed exactly the
risk flagged above.** `gemini-2.5-pro` returned a hard 404 ("no longer available to new
users"); its suggested replacement, `gemini-3.1-pro` (behind the `gemini-pro-latest` alias),
returned a 429 with a $0 free-tier quota on the key used for this run. `gemini-2.5-flash` and
the `gemini-flash-latest`/`gemini-flash-lite-latest` aliases all worked. `DEFAULT_MODEL` and
`CHEAP_MODEL` (`discovery/llm_client.py`) are now `gemini-flash-latest` and
`gemini-flash-lite-latest` — Google's own auto-updating aliases, chosen specifically so this
exact failure mode (a dated snapshot ID quietly aging out) doesn't recur; `--model` on
`cua discover` still overrides this for anyone with pro-tier access. The genuine discovery run
this produced is committed at `evidence/runs/discover-5545f083/`.

**2026-08-23 — Groq fallback added after repeated manual testing hit both a transient 503
and a fully-exhausted 429 free-tier quota in the same session.** See "LLM provider fallback:
Groq (Llama 4 Scout)" below for the full design — the short version: `GroqLLMClient`
(`meta-llama/llama-4-scout-17b-16e-instruct`, chosen for vision support) joins the existing
`LLMClient` behind a `FallbackLLMClient` that both satisfy the same `DiscoveryLLM` Protocol,
active only when `GROQ_API_KEY` is set. Constitution Principle II was amended (v1.2.0) first
to generalize its enforcement from naming `google.genai` specifically to "any LLM provider
SDK," since `discovery/` now has two. This maps to no requirement ID in
docs/requirements-traceability.md — see the section below for why that's the correct
treatment, not an oversight.

## LLM provider fallback: Groq (Llama 4 Scout), beyond-assignment-scope addition

**This entire section maps to no requirement ID in `docs/requirements-traceability.md`.** The
assignment brief never asked for multi-provider fallback; it is being added purely for
operational resilience, discovered as a real need when Gemini's free tier returned both a
transient `503` (server-side overload) and a `429` (quota exhausted) mid-session. Per
Constitution X/XI, this is recorded here as a deliberate, defensible addition — not folded
into R1.2's traceability row as if the brief required it, and to be called out explicitly in
`/REPORT.md`'s Cuts section when implemented, the same way the existing capability-catalog
stretch goal is handled.

- **Decision**: When `GROQ_API_KEY` is set, `cua discover` wraps the Gemini `LLMClient` and a
  new `GroqLLMClient` in a `FallbackLLMClient` (`discovery/fallback_client.py`), both
  implementing the existing `DiscoveryLLM` Protocol — `discovery/loop.py` and
  `cli/main.py::discover()` require zero changes to their call sites, since they already
  depend only on the Protocol, not the concrete Gemini class. Fallback is STICKY per run: once
  Gemini fails once, the rest of that discovery run stays on Groq rather than flip-flopping
  between providers mid-flow (different models have different tendencies; an artifact
  distilled from an inconsistent mix of decision-makers is harder to reason about). Only
  `google.genai.errors.ServerError`/`ClientError` trigger fallback — never a bare
  `except Exception`, so a bug in our own code is never silently rerouted and masked. Absence
  of `GROQ_API_KEY` means no fallback is configured — `cua discover` still works Gemini-only,
  exactly like `GEMINI_API_KEY`'s existing absence behavior (a clear message, not a crash).
- **Fallback model**: `meta-llama/llama-4-scout-17b-16e-instruct` via Groq's OpenAI-compatible
  chat-completions API, overridable with a new `--fallback-model` flag on `cua discover` —
  symmetric with the existing `--model` flag for Gemini, per `contracts/cli.md`. Chosen over
  the `openai/gpt-oss-*` family specifically because Scout is vision-capable — `gpt-oss` is
  text-only and would silently drop the screenshot (supporting context per FR-004) whenever
  the fallback is active, which is a real behavior change worth avoiding rather than accepting
  by default.
- **Tool-schema shape deliberately diverges from the Gemini client**: Gemini's function-
  calling schema has limited `anyOf`/discriminated-union support, which is why
  `discovery/llm_client.py` exposes one flat function per `Action` kind (see "Action union →
  Gemini function declarations" above). Groq/OpenAI's tool-calling supports full JSON Schema
  natively, so `discovery/groq_client.py` exposes a single `perform_action` tool whose
  parameters schema is the real `Action` discriminated union, and parses a returned tool call
  straight into `Action.model_validate(...)`. Propagating Gemini's per-kind-function workaround
  into a client for a provider that doesn't have that limitation would carry a Gemini-specific
  constraint into code that doesn't need it.
- **Shared code**: `_resolve_target()`/`_current_value()` (element_ref -> real
  `TargetDescriptor` reconstruction) are provider-agnostic already and must be extracted into a
  module both clients import, not duplicated between `llm_client.py` and `groq_client.py`.
- **Evidence**: `discovery/loop.py`'s `decision` log event, and `DiscoveryDecision` itself,
  record which provider/model produced each decision (see data-model.md) — this strengthens
  the existing "structured log of what the agent did and why" requirement (FR-032/R5.1) rather
  than adding new scope, since a reviewer can now see exactly when and why a run fell back.
- **Alternatives considered**: `openai/gpt-oss-120b`/`gpt-oss-20b` via Groq (rejected as the
  primary choice — text-only, would drop multimodal grounding); tuning `google-genai`'s own
  `HttpRetryOptions` (attempts/max_delay) instead of adding a second provider (a real,
  complementary option, not mutually exclusive with this one, but insufficient alone — it
  raises the odds a transient blip is absorbed, but does nothing for a fully quota-exhausted
  key, which is the other failure mode actually observed); a hand-rolled retry loop duplicating
  `google-genai`'s own tenacity-based retry (rejected — Constitution IX, don't duplicate logic
  a vendor SDK already provides).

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
