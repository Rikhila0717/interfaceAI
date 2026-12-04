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
Groq" below for the full design — the short version: `GroqLLMClient` joins the existing
`LLMClient` behind a `FallbackLLMClient` that both satisfy the same `DiscoveryLLM` Protocol,
active only when `GROQ_API_KEY` is set. Constitution Principle II was amended (v1.2.0) first
to generalize its enforcement from naming `google.genai` specifically to "any LLM provider
SDK," since `discovery/` now has two. This maps to no requirement ID in
docs/requirements-traceability.md — see the section below for why that's the correct
treatment, not an oversight.

**2026-08-23 — fallback model re-pinned after a genuine live fallback test found the
originally-chosen model fully deprecated.** `meta-llama/llama-4-scout-17b-16e-instruct` (the
vision-capable pick this section originally justified) no longer exists in Groq's catalog at
all — a real 404 from the live API (`model_not_found`), confirmed absent from
`client.models.list()` and from Groq's own public docs. A second live probe established there
is currently **no** vision-capable model on Groq at all: `openai/gpt-oss-120b` hard-400s
("messages[0].content must be a string") the instant an `image_url` content part is sent,
rather than silently ignoring it — exactly the failure mode this module's original pick was
chosen to avoid, now unavoidable because the model that avoided it is gone. `DEFAULT_MODEL`
is now `openai/gpt-oss-120b`, and `groq_client.py::decide()` sends text-only content
unconditionally — the screenshot (FR-004 supporting context) is dropped on the Groq path; the
accessibility-tree inventory, the primary signal, is unaffected. With this fix, a genuine live
fallback ran end to end: an intentionally-invalidated `GEMINI_API_KEY` produced a real
`ClientError` (400), `FallbackLLMClient` switched to Groq, and three real, correctly-reasoned
decisions followed (`type` the member ID, `click` search, `read` the balance cell) — evidence
at `evidence/runs/discover-d702e013/`. That run separately surfaced an unrelated, pre-existing
bug: after a `dead_end`-triggered intervention sat unresolved for ~37 minutes, the headed
Chromium browser was no longer reachable when the run resumed
(`playwright_adapter.py::_capture_screenshot` raised `TargetClosedError`, uncaught, crashing
the process) — this affects any long-pending human escalation regardless of LLM provider, so
it is unrelated to this addition, but real and fixed while here: `SurfaceUnavailableError`
(`surface/protocol.py`) is now part of `SurfaceAdapter.observe()`'s documented contract,
raised by `PlaywrightAdapter` on a closed page and caught cleanly at every `observe()`/`act()`
call site in `discovery/loop.py` as a new `surface_unavailable` `StopReason` — see `/REPORT.md`
Determinism & error handling and `docs/requirements-traceability.md` R1.3/R6.4.

**2026-08-24 — cost/reliability hardening after a real Groq 429 during manual testing.**
Bounded `history_summary` (`HISTORY_WINDOW=15`), lossless-trimmed inventory serialization,
`GroqLLMClient`'s request restructured into real multi-turn messages for Groq's automatic
prompt caching, `max_retries` raised to 5, and a new `LLMUnavailableError`/`llm_unavailable`
stop reason so an exhausted-retry provider error stops cleanly instead of crashing. See "LLM
provider fallback: Groq" below for the full dated account and the alternatives explicitly
declined (server-side conversation state, a retry queue, a smaller default model).

## LLM provider fallback: Groq, beyond-assignment-scope addition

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
- **Fallback model**: `openai/gpt-oss-120b` via Groq's OpenAI-compatible chat-completions API,
  overridable with a new `--fallback-model` flag on `cua discover` — symmetric with the
  existing `--model` flag for Gemini, per `contracts/cli.md`. Originally `meta-llama/llama-4-
  scout-17b-16e-instruct` for its vision support; re-pinned 2026-08-23 after a live fallback
  test found Scout fully removed from Groq's catalog and confirmed, by direct API probe, that
  no currently-available Groq model accepts an image input at all — see the dated entry above.
  `groq_client.py::decide()` sends text-only content as a result; the accessibility-tree
  inventory (FR-004's primary signal) is unaffected, only the supporting screenshot is dropped
  on this path.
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
- **Alternatives considered**: `meta-llama/llama-4-scout-17b-16e-instruct` (the original pick,
  vision-capable — rejected only in the sense that reality rejected it first: fully removed
  from Groq's catalog as of the 2026-08-23 live test above); `qwen/qwen3.6-27b` and
  `groq/compound`/`compound-mini` (the only other models on this account at the time, all
  text-only — `gpt-oss-120b` was chosen among these for being the largest/most capable, not
  for any multimodal advantage none of them have); tuning `google-genai`'s own
  `HttpRetryOptions` (attempts/max_delay) instead of adding a second provider (a real,
  complementary option, not mutually exclusive with this one, but insufficient alone — it
  raises the odds a transient blip is absorbed, but does nothing for a fully quota-exhausted
  key, which is the other failure mode actually observed); a hand-rolled retry loop duplicating
  `google-genai`'s own tenacity-based retry (rejected — Constitution IX, don't duplicate logic
  a vendor SDK already provides).

### 2026-08-24 — cost/reliability hardening after a live manual-test run hit a real Groq 429

Running the Scenario 1 walkthrough from `manual-tests.md` (a genuinely long, multi-field-form
discovery run) exhausted the account's free-tier 8K-tokens/minute budget on `gpt-oss-120b` and
crashed with an uncaught `groq.RateLimitError`. Investigation (not guesswork — verified against
Groq's own docs and the actual account's rate-limit response) found: `_serialize_inventory()`
and the flattened `history_summary` string were resent in full, growing, on every single call,
with no bound; and no code path translated an exhausted-retry provider error into a clean stop
the way `SurfaceUnavailableError` already does for a dead browser. Five changes, all beyond
assignment scope (this whole section maps to no requirement ID):

- **Bounded `history_summary`** (`discovery/loop.py`, `HISTORY_WINDOW = 15`): computed fresh
  each call from the last N decisions instead of accumulated unboundedly, with a
  `"[N earlier step(s) omitted]"` marker when truncated. Deliberately generous — every real run
  observed live finishes in 3-8 steps, so this is a safety valve for pathological runs (loops,
  repeated recovery), not a per-run cost optimization; it benefits both providers identically
  since both build their prompt from the same `history_summary: str` Protocol parameter.
- **Trimmed, de-duplicated inventory serialization** (`discovery/target_resolution.py`,
  `serialize_inventory()` — extracted from the copy previously duplicated verbatim in both
  `llm_client.py` and `groq_client.py`): omits empty/default JSON keys instead of always
  sending them, and skips elements with no accessible name/text/value (genuinely
  unreferenceable). Both trims are lossless — nothing the model could have meaningfully used is
  removed. `ref` numbering stays keyed to each element's *original* index into `elements`,
  never a compacted re-numbering, since `resolve_target()`/`current_value()` and replay's own
  observation handling depend on that same list being index-stable.
- **Restructured `GroqLLMClient`'s request into real multi-turn `messages`** (system prompt,
  then a stable `"Goal: ..."` message, then one message per bounded-history line, then the
  always-fresh inventory last) instead of one flattened string, so Groq's automatic
  prefix-based prompt caching — confirmed via Groq's docs: automatic for `gpt-oss` models,
  cached tokens don't count against rate limits — can actually apply to the stable prefix.
  Live-verified against the real API post-change (a real `decide()` call, correct decision
  returned). Explicit, accepted tradeoff: the bounded/sliding history window means the cached
  prefix resets once a run exceeds `HISTORY_WINDOW`, so this mainly benefits the common case
  (short runs, prefix never truncates) plus the system-prompt/tool-schema portion, which stays
  cached for the whole run regardless of history length.
- **`max_retries=5`** on the Groq client (default 2). Complements the above, doesn't replace
  it — more chances for a call to land if the account's per-minute budget frees up mid-backoff,
  but doesn't reduce how many tokens a call costs.
- **`LLMUnavailableError`** (`discovery/llm_client.py`, alongside the `DiscoveryLLM` Protocol):
  raised by `GroqLLMClient.decide()` when `groq.APIError` survives every retry, caught at
  `loop.py`'s single `decide()` call site as a new `surface_unavailable`-sibling stop reason,
  `llm_unavailable` — the exact crash this investigation started from. Deliberately not raised
  by `LLMClient` (Gemini): `FallbackLLMClient` needs the *raw* `ServerError`/`ClientError` from
  the primary to decide whether to fall back at all; translating them earlier would break that
  detection. A bare Gemini-only run (no `GROQ_API_KEY`) exhausting Gemini's own retries remains
  a known, separate, not-yet-covered gap — see `/REPORT.md` Cuts.

**Considered and explicitly declined**: server-side/stateful conversation APIs (neither
provider's client used here offers this — `google-genai`'s `client.chats` and Groq's
chat-completions are both client-side history replay under the hood, confirmed by reading the
SDK source, not assumed); a queue to retry stuck LLM calls asynchronously (rejected —
architecturally wrong for a live, synchronous, single-operator system driving one real browser
session in real time, and explicitly the kind of "scaling infrastructure" the brief says not
to build; see Constitution IX and the brief's anti-goals); switching `DEFAULT_MODEL` to
`gpt-oss-20b` (rejected after checking Groq's actual rate-limit table — `20b` and `120b` share
an identical 30 RPM/8K TPM free-tier limit, so this would not have raised the ceiling the way
it first appeared it might).

Verified by 12 new unit tests (`test_target_resolution.py`, `test_discovery_history_bounding.py`,
`test_groq_client.py`) plus the full existing suite (104/104), `mypy --strict`, `ruff check`,
and one live call against the real Groq API confirming the restructured message format is
accepted and still produces a correct decision.

### 2026-08-24 — two real bugs found by the first live run under the hardening above

Manually running the `manual-tests.md` Scenario 1 goal (open a new sub-account) surfaced two
genuine bugs, both traced against real evidence, not guessed, and both fixed:

**Bug 1 — the inventory-trimming "lossless" filter (this same session's item 2 above) was
not actually lossless.** `_is_worth_showing()` skipped any element with no accessible name,
text, or value — which silently hid every *empty, not-yet-filled-in form field* from the
model, since an untouched `<input>` starts with exactly that shape. Two live runs in a row
watched the model reference the adjacent static `"Member ID:"` label cell instead of the real
`memberId` textbox (which had gone missing from its own prompt), producing a genuine
zero-progress `dead_end` both times — correctly detected and escalated, but caused entirely
by this bug, not a model-quality issue as first suspected. Fixed:
`target_resolution.py::_ALWAYS_SHOW_ROLES` (`textbox`, `searchbox`, `checkbox`, `radio`,
`combobox`, `button`, `link`) are now always shown regardless of current content; only
genuinely structural/decorative roles (`cell`, `row`, `heading`, etc.) are skipped when
blank. `tests/unit/test_target_resolution.py::test_blank_interactive_elements_are_never_
skipped` is the regression test; the sibling test that had baked in the wrong assumption
(`role="textbox"` for a "should be skipped" fixture) was corrected to use a non-interactive
role instead.

**Bug 2 — `timeout_seconds` counted time spent waiting for a human to resolve an
intervention.** After the fix above, a run's real work took ~30 seconds before hitting a
*genuine* (non-bug) dead end — the model redundantly re-selected the `accountType` dropdown's
already-selected default (`<option>` with no `selected` attribute defaults to the first
entry per HTML spec; confirmed directly from the run's own `step_0003_observation.json`
showing `value: "savings"` *before* the model's `select` action) — a real zero-progress
action the detector correctly caught. Resolving it took ~4m49s of human response time; the
run then timed out immediately on resume, because `start_time` (`loop.py`) is captured once
before the loop begins and `wait_for_resolution()`'s blocking wait was never excluded from
the elapsed-time calculation — the budget meant to catch a runaway *agent* was being consumed
by however long a *human* took to notice and act on an escalation that exists specifically to
let them deliberate. Fixed: a `paused_seconds` accumulator now tracks time spent inside
`wait_for_resolution()` and is subtracted from the elapsed-time check. Provider-agnostic —
this was found via the Groq-fallback manual-testing session but affects any long-pending
intervention regardless of which LLM is in use, same as the earlier `SurfaceUnavailableError`
fix. `tests/unit/test_discovery_timeout_pauses_for_intervention.py` proves it with a
deliberately-slow fake operator (1s) against a budget too tight to survive that wait if it
still counted (0.5s).

Both fixes map to no requirement ID (Bug 1 lives entirely inside the beyond-scope Groq
hardening from earlier this session; Bug 2 strengthens existing required behavior — R1.3
stopping conditions, R6.4 resume — the same treatment as `SurfaceUnavailableError`). Verified
by 2 new unit tests plus the full suite (106/106), `mypy --strict`, `ruff check`, and two live
`cua discover` runs against the real Groq API confirming the fixes end to end (correct
targeting of `e5`/`e6` form fields; a slow-resolved intervention no longer causing an
immediate timeout on resume).

**A third, non-bug observation from the same manual-testing session.** Of three live
sub-account discovery attempts (all Groq — Gemini was down every time), one succeeded
straight through by correctly recognizing the `accountType` dropdown already showed the
required "Savings" default and skipping it; two redundantly re-selected the same
already-correct value, producing a real zero-progress `dead_end` (correctly detected and
escalated both times — confirmed via `state_hash`/`value` in the observation snapshots,
identical root cause both times). This is `gpt-oss-120b`'s own run-to-run sampling
non-determinism — same prompt, same tools, same page state, different outcome — not a
deterministic "Groq is broken" pattern and not a code bug (`target_resolution.py`/`loop.py`
were re-verified correct against the evidence both times). Not fixable in application code;
addressed instead with an explicit instruction added to `discovery_groq_v1.md`: check a
field's current `value`/`text` before acting on it, and skip fields that already match what
the goal requires rather than re-selecting/re-typing them. A prompt change reduces, but
cannot guarantee eliminating, a smaller free-tier model's instruction-following gaps.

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
