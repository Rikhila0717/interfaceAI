# Report

## Architecture

The system has three phases sharing one perception/action seam. `SurfaceAdapter`
(`surface/protocol.py`) — `observe() -> Observation`, `act(Action) -> ActionResult` — is the
only interface `discovery/` and `replay/` ever depend on; `PlaywrightAdapter` is the one real
implementation (accessibility-tree-first, screenshot as supporting context only, per FR-004),
and `DesktopAdapter` is a second, typed, documented-but-unimplemented Protocol conformer
proving the seam generalizes beyond browsers.

1. **Discovery** (`discovery/loop.py`): an observe → decide → act loop against
   `DiscoveryLLM` (a Protocol; only module allowed to import `google.genai`). Every candidate
   action passes through `authorize()` (`policy/engine.py`) before it reaches the adapter; a
   risky/irreversible one additionally pauses for interactive human confirmation (FR-029).
   Stops on goal-reached, step-budget, timeout, a dead-end escalation (User Story 4), a policy
   refusal, or the surface/LLM becoming unavailable.
2. **Distillation** (`discovery/distill.py`): a successful run becomes a draft `CapabilitySpec`
   — steps, ranked target signals, checkpoints derived from real post-action content, and
   (where declared) parameterized/secret-redacted action values. Never the raw model
   transcript (FR-006).
3. **Replay** (`replay/executor.py`): `replay_capability()` resolves each target through the
   locator ladder (`replay/resolver.py`), authorizes every action through the same
   `authorize()` choke point, verifies every checkpoint, and classifies any failure via
   `replay/classify.py` into a known business outcome, a bounded recovery, or — if neither
   matches and an operator console is available — a live human escalation, before finally
   reporting a hard failure.

Four choke points recur through all three phases, each with exactly one implementation, never
duplicated: `authorize()` (policy), `redact()` (evidence/secrets), `ControlLease`/
`require_holder()` (who may act right now), and `ArtifactStore` (the filesystem is the
database — PostgreSQL/object storage are a documented, unbuilt upgrade path behind the same
Protocol).

## Artifact schema

A `CapabilitySpec` (`artifact/models.py`) is a contract, not a step list: ordered `StepSpec`s
(each an `Action` template plus a structured `Checkpoint`, never a free-text assertion), typed
`InputParamSpec`s (with `secret: bool` and optional `ValidationRule`), typed
`OutputFieldSpec`s (each carrying a `source: TargetDescriptor` so replay re-reads the *live*
value, not a discovery-time snapshot), an overall `success_condition`, declared
`known_outcomes` (a stable code plus a detection condition), and bounded `recovery_policies`.
Every target is a `TargetDescriptor` with **at least two** independent `TargetSignal`s, ranked
by `robustness_rank` — the schema itself forbids a single-fragile-selector artifact via
`Field(min_length=2)`, not just a convention.

Every artifact carries `schema_version`, a `content_hash` the store recomputes itself (never
trusting a caller-supplied hash), and a `review_state` (`draft`/`approved`) reachable at
`approved` only through the operator console's or CLI's explicit approval action — never
automatically (FR-048). A new discovery run under an existing name is always a new draft
version, never an overwrite (FR-049); replay resolves to the current approved version unless a
caller pins one. `artifact/schema_export.py` exports the corresponding JSON Schema
(`artifact/schema/capability.schema.json`) so the contract is machine-checkable outside Python.

## Determinism & error handling

The determinism boundary is enforced, not just documented:
`tests/boundary/test_determinism_boundary.py` statically parses every module's imports and
fails the build if `replay/` transitively imports `discovery/` or any LLM SDK. Every replay in
this repo's test suite and every live demo ran with `GEMINI_API_KEY` unset.

Every replay result is exactly one of three shapes (`ReplaySuccess`/`ReplayBusinessOutcome`/
`ReplayHardFailure`), never an unclassified exception — `tests/integration/test_replay_faults.py`
exercises all six injected mock-console faults live and asserts this. `replay/classify.py` is
the single place a checkpoint failure becomes a known business outcome (prioritized over
recovery), a bounded recovery retry, or — the residual case — either an immediate hard failure
or a live human escalation, depending on whether an operator console is wired in.

Locator resolution never guesses: `replay/resolver.py` tries a target's signals in robustness
order, the first unambiguous match wins, a lower-ranked match is flagged `DriftWarning` (not a
failure — proven live in the cross-institution demo below), and an ambiguous match is a hard
stop. Checkpoints are derived per action kind from real post-action content — `field_value_equals`
for `type`/`select`, `url_matches` for `navigate`, otherwise the distinctive new element text
that appeared (`text_present`) — not a single structural URL check that could be trivially
true on a `<frameset>` app where the top-level URL never changes (see Cuts history in git log
for how this was found and fixed).

**Live, non-synthetic testing found and fixed seven real bugs during development** (each with
reproduction evidence in `research.md`/git history, not asserted from memory): a missing
entry-navigate step in every distilled artifact; an output-resolution failure that bypassed
escalation; a headed browser unreachable after a long-pending intervention, now a clean
`SurfaceUnavailableError` stop instead of a crash; vacuous frameset checkpoints masking a real
validation failure as a false success, fixed by the content-based checkpoints above; an
uncaught EOF on a declined risky-action confirmation prompt losing the run's evidence instead
of stopping cleanly; a crashed-but-not-`is_closed()` browser renderer silently producing an
empty observation instead of a typed failure (fixed via Playwright's `crash` event, plus
exception handling `replay/executor.py` was missing entirely for it); and a discovery timeout
budget that included time spent waiting for a human to resolve an intervention, timing a run
out the instant it resumed. Each has a dedicated regression test (`tests/unit/test_discovery_surface_unavailable.py`,
`tests/unit/test_distill_checkpoint_conditions.py`, `tests/unit/test_confirm_risky_action_cli.py`,
`tests/unit/test_replay_surface_unavailable.py`, `tests/integration/test_playwright_crash_detection.py`,
`tests/unit/test_discovery_timeout_pauses_for_intervention.py`).

## Heterogeneity & multi-tenant

`SurfaceAdapter` separates *how you perceive/act* from *the recorded flow* — `discovery/` and
`replay/` see only `Observation`/`Action`/`ActionResult`, never a Playwright type.
`surface/desktop_adapter.py` is a second, real, typed Protocol conformer (a documented
`NotImplementedError`, not a bare stub) proving the seam generalizes beyond browsers.
`InstitutionOverride` (`artifact/override.py`, FR-018) is the analogous seam on the artifact
side: a small YAML file, colocated with the capability it patches, patching only target
signals, business-outcome detections, and (see below) checkpoints — step order, parameters,
and outputs are provably untouched (`test_institution_override.py`). No re-recording, no code
change.

Live testing on the shipped `variant_b` mock (different branding/labels/layout, identical
routes) found that a relabeled button needed **no** override — the locator ladder's
`role_and_text` fallback resolved it anyway, flagged as `DriftWarning` — while free-text
business-outcome and checkpoint text did. `InstitutionOverride` was extended with
`checkpoint_overrides`/`success_condition_override` (beyond FR-018's literal "control targets
or business-outcome definitions" text) once distilled checkpoints became real content checks
rather than a frameset-trivial `url_matches`: a real checkpoint is exactly as
institution-specific as the free-text outcome detection FR-018 already carves an override out
for, so leaving it unpatchable would have quietly broken cross-institution reuse for any
capability with a genuine checkpoint. `capabilities/lookup-member-balance/overrides/variant_b.yaml`
demonstrates it live end-to-end: `cua replay lookup-member-balance --institution variant_b`
exits 0 with the correct output and one drift warning, zero changes to the base artifact. What
overrides still cannot patch (`NavigateAction.url`) is in Cuts.

## Escalation & handoff

A stuck `cua discover`/`cua replay` process and a separately-running `cua serve-console`
process each hold their own `LeaseStore` (`control/lease.py`) pointed at the same `evidence/`
directory — `raise_intervention()`/`resume()`/`abort()`/`fail()` write small JSON files;
`wait_for_resolution()` polls. No database, no queue, no websocket, consistent with the
brief's exclusion of "scaling infrastructure." Live-verified: a real `cua replay` process
genuinely blocked on a real intervention; a real, separately-started console listed it,
served a real screenshot of the stuck page, and a `resume`/`abort`/`fail` POST genuinely woke
it back up. The console never touches the live browser — it coordinates the lease, it does
not proxy pixels — a human resolves an intervention by operating that *same, already-open*
window directly (R6.3).

Resume re-verifies; it never blindly continues (FR-039). Both `discovery/loop.py` and
`replay/executor.py::_escalate_unrecoverable()` re-observe the surface immediately on resume
and log a `handoff_before_after` event pairing it with the pre-handoff reference (R6.5). For
replay this is exactly retrying the failed step — if the step's own side effect already
changed the page, resuming re-escalates with a *different* observed error rather than a false
success; a capability author who wants idempotent recovery should express it as a
`RecoveryPolicy` instead of relying on manual resume.

Abort/fail both surface as `ReplayHardFailure` (the documented three-shape `ReplayResult`, no
fourth invented), distinguished by the `error` prefix; for discovery, abort is a distinct
`human_aborted` `StopReason` and fail reports the *original* stuck reason. `PlaywrightAdapter.act()`
is the single enforcement point for `ControlLease.holder` (R6.7) — a `ControlError`, never
silently folded into a normal action failure.

## Safety

The allowlist (`policy/engine.py::authorize()`, FR-027/028) is default-deny and
destination+action-kind scoped, and is the same choke point in both `discovery/` and
`replay/` — no second implementation. For the shipped mock — a `<frameset>` app whose
top-level `current_url` never changes once loaded — a URL-only allowlist structurally cannot
see which frame-internal route an action actually targets, so the shipped config's top-level
entry has to permit every action kind at that one destination to let discovery function at
all, including the sub-account `Submit` click; `config/allowlist.yaml`'s own header documents
this limitation and its consequence explicitly. The allowlist and the risk gate are separate
code paths with no shared implementation, but for *this app's shipped config* the allowlist's
role is coarse ("is the agent inside an approved site at all"); the actual, independently
tested block on the one destructive action is `classify_risk()` plus the
`human_confirmed_when_recorded`/`review_state == approved` check in `replay_capability()` —
unattended replay refuses it unless both hold, verified across all three combinations in
`tests/unit/test_risky_step_refusal.py`. Extending `Observation` to carry a frame-aware URL so
the allowlist could regain per-route granularity here is a natural next step, not built now
(see Cuts). Separately, `authorize()` allows an action if *any* matching entry permits the
kind (additive, not "most specific wins"), which is why the bare member-detail entry is
anchored to exactly five digits rather than a broad `/members/*` wildcard that would leak into
the sub-account path too.

Risk classification (`policy/risk.py::classify_risk()`, FR-028) matches a target's accessible
label against a narrow list of committing verbs (submit/confirm/approve/transfer/withdraw/
delete/remove/close/pay/send); `read`/`navigate`/`wait` are always `safe_reversible`. A risky
action pauses discovery for an explicit human decision (refusal, not silent approval, when no
confirmer is available — `tests/unit/test_discovery_confirmation.py`).

Secrets never reach artifacts or evidence (FR-031). At replay, a `secret: true` parameter's
CLI value is an environment-variable *name*, never the literal; it's resolved from
`os.environ` just-in-time and registered with `redact()` before any write can happen
(`tests/unit/test_secret_parameters.py`). At distillation, an operator-supplied binding
replaces a matching literal with a `"{name}"` reference before the artifact is ever saved
(`tests/unit/test_distill_secret_bindings.py`). **Known gap**: the binding is supplied *after*
the run, but discovery writes evidence live *during* it — a secret typed during discovery can
already be flushed unredacted before distillation happens; closing this needs declaring secret
fields before the run starts (a future `--secret-field` flag) — see Cuts.

## Agent harness upgrade: declared extensions (EXT-1 through EXT-6)

`specs/002-agent-harness-upgrade/` is a deliberate, beyond-assignment-scope feature, same
category as the Groq LLM-provider fallback below — every capability it adds maps only to an
extension ID (`EXT-1` through `EXT-6`, `EXT-5` split `a`/`b`/`c`) declared in that spec's own
Scope note, never folded into `docs/requirements-traceability.md` as if it satisfied an `R*`/
`N*`/`D*` row (Constitution Principle XI; re-confirmed at that spec's own plan/task-generation
sign-off). Recorded here, not during planning, since this section records what was actually
built:

- **EXT-1 — AI assistant replays an approved workflow.** `cua mcp-serve`
  (`src/cua/mcp_server/`): a stdio MCP server exposing `list_workflows`/`replay_workflow`/
  `get_run_report`, approved-only, no secrets, no draft visibility, typed `busy`/`needs_human`
  outcomes alongside the existing three `ReplayResult` shapes. A new cross-process run lock
  (`src/cua/control/run_lock.py`) enforces "at most one browser-using run at a time" across the
  MCP server and the CLI, not just within one process.
- **EXT-2 — Sensitive page content scrubbed before the model sees it.**
  `src/cua/evidence/redact.py::redact_inventory()`, called from `discovery/llm_client.py` and
  `discovery/groq_client.py` (the real model-bound prompt) and from `discovery/loop.py` (the
  `FR-031` redacted-field count); see Safety's Known gap above for the one thing it does
  *not* close.
- **EXT-3 — Reusable workflows with declared inputs.** `cua discover --bind`/
  `--bindings-file` (`src/cua/cli/main.py::ParameterBinding`/`_resolve_bindings`), wired into
  `distill()`'s existing (previously CLI-unreachable) `input_parameters`/`parameter_bindings`
  arguments. Writing its integration test surfaced and fixed a real, pre-existing
  `discovery/distill.py` bug — see Cuts.
- **EXT-4 — Reliability measured across UI variations, without a model.**
  `cua eval reliability` (`src/cua/evals/reliability.py`) — see the dedicated section below.
- **EXT-5a — Hooks guard every action.** `src/cua/harness/hooks.py`'s `HookChain` plus three
  built-in hooks (`SafetyHook`/`RedactionHook`/`AuditLogHook`), thin delegations to the
  existing `authorize()`/`redact()`/audit-log writer — zero duplicated logic. Wired once into
  `discovery/loop.py` and `replay/executor.py`'s existing call sites; a future hook needs only
  `HookChain.register()`, never another edit to either loop.
- **EXT-5b — Killed discovery resumes without repeating work.**
  `src/cua/discovery/checkpoint.py`'s `DiscoveryCheckpoint` (atomic write, redact-before-write)
  plus `cua discover --resume RUN_ID`. A live-state mismatch on resume raises a human-decision
  request through the existing `LeaseStore`/`InterventionRequest` path, never a guess.
- **EXT-5c — Trajectory evaluator with a measured, honestly-reported baseline.**
  `cua eval trajectory` (`src/cua/evals/trajectory.py`) — see the dedicated section below.
- **EXT-6 — Step-level traces exportable for external tracing tools (P3, optional).**
  `src/cua/observability/otel_export.py`'s `TraceExporter` — off by default, `opentelemetry`
  imported only when enabled, OpenTelemetry GenAI semantic-convention attributes, every
  attribute redacted. Independently testable and built to spec; wiring its span context
  managers around a real `cua discover`/`cua replay` run is a documented extension point, not
  built now — see Cuts.

## Agent harness upgrade: trajectory evaluation (EXT-5c, FR-025/027/028)

A step-sequence-scoring trajectory evaluator (`src/cua/evals/trajectory.py`, `cua eval
trajectory`) measures discovery by its *path*, not just its ending: steps-to-goal median/p90,
stop-reason distribution, goal-reached rate, and a wasted-step count (repeated
`(action.kind, target signal)`, or no observable `state_hash` change). As FR-027 requires, a
baseline was captured against the pre-change codebase (before `harness/hooks.py` was wired into
`discovery/loop.py` and before `discovery/checkpoint.py` landed), and a second, identical
(goal/target/N) run was captured after both landed — same goal, same target, same `--runs 10`,
real Gemini+Groq provider chain both times, no `--offline`.

- **Before** (pre-hooks, pre-checkpoint):
  `evidence/evals/trajectory-look-up-member-12345-and-read-their-curr-20261203T200439Z.{json,md}`
  — `goal_reached_rate=0.80` (8/10), `steps_to_goal_median=2.0`, `steps_to_goal_p90=2.0`,
  `wasted_step_total=2`, `stop_reason_distribution={goal_reached: 8, dead_end: 2}`.
- **After** (post-hooks, post-checkpoint):
  `evidence/evals/trajectory-look-up-member-12345-and-read-their-curr-20261204T005513Z.{json,md}`
  — `goal_reached_rate=1.00` (10/10), `steps_to_goal_median=2.0`, `steps_to_goal_p90=2.0`,
  `wasted_step_total=0`, `stop_reason_distribution={goal_reached: 10}`.

**Honest reading (FR-028)**: every metric held steady or improved; none regressed. Reporting
this as a *caused* improvement would overclaim — the hook chain and checkpoint writes are
bookkeeping wrapped around actions the model already decided to take (an ascending-priority
`pre()`/`post()` call around each action, and a redact-then-atomic-write after each completed
step); neither changes what the model is shown or how a decision gets made, so neither has a
plausible causal path to a *better* decision. The two `dead_end` runs in the "before" sample are
far more likely explained by ordinary run-to-run model nondeterminism (both runs used the live
Gemini/Groq chain, not a fixed seed) than by anything the hook/checkpoint work removed. What this
comparison *does* establish, which is what FR-027/FR-028 actually ask for: the hook chain and
checkpoint writes added no measurable overhead-driven degradation to steps-to-goal or wasted
steps — the two P1 safety/resilience additions (EXT-5a, EXT-5b) did not cost anything on the one
axis this evaluator exists to catch a regression on.

## Agent harness upgrade: reliability measurement (EXT-4, FR-035-039)

A model-free `cua eval reliability` command (`src/cua/evals/reliability.py`) replays a chosen
set of already-*approved* `CapabilitySpec`s against a chosen set of named `UIVariation`s —
each an `InstitutionOverride` name, a `mock_target.faults.FaultKind` name, or both combined
(`institution:fault`) — repeated N times, with no LLM and no discovery in the loop
(Constitution II: this module imports only `replay/`/`mock_target/`/`artifact/`). A
`FaultKind` variation is scoped by appending `?fault=` to the entry step's URL, reusing the
mock server's own existing session-cookie convention rather than inventing a second
fault-injection path.

**Decision, recorded per the brief's "make a decision and say why" instruction**: the
measured `overall_success_rate` is `(success + business_outcome) / total`, not
`success / total` alone. A `ReplayBusinessOutcome` is a classified, correctly-detected
resolution (e.g. "no such member") — exactly as legitimate an outcome as `ReplaySuccess` in
every other place this codebase's `ReplayResult` three-way classification is used
(Constitution VI: never conflate a classified outcome with an actual failure). Counting it
against reliability would make a workflow's measured reliability look artificially worse for
variations *designed* to trigger an expected business outcome rather than a crash. Only
`ReplayHardFailure` counts against the measured rate — the one outcome that genuinely means
"this UI variation broke something."

**Two real, live findings from exercising this against the actual committed artifacts and
the shipped `config/allowlist.yaml` (T057, `quickstart.md` run end to end)**:

1. Running `cua eval reliability --workflow lookup-member-balance --variation variant_b`
   against a mock server actually serving `variant_a` (the committed artifact's recorded
   institution) correctly produces a hard failure for the `variant_b` variation — not a bug,
   but the cross-institution limitation already documented above (`InstitutionOverride`
   cannot patch `NavigateAction.url`, so a second institution must be served on the same
   host:port as the first) surfacing exactly where it should: as a measured,
   honestly-reported reliability gap, not a silently-skipped variation.
   `tests/integration/test_reliability_against_variants.py` exercises the
   construction-and-apply *path* for an institution-named variation with a deliberately no-op
   override (isolating the plumbing from this separately-documented, separately-accepted
   limitation).
2. A genuine bug, found and fixed: `config/allowlist.yaml`'s bare frameset entry
   (`"http://localhost:8000/"`) is an *exact* fnmatch pattern — it does not match the
   `?fault=<kind>`-suffixed destination a `FaultKind` variation navigates to, and since this
   is a `<frameset>` app whose top-level `current_url` never changes once loaded (see Safety
   above), *every* action for the rest of that session — not just the first navigate — was
   being checked against that same query-stringed destination and refused. `cua eval
   reliability --variation <any FaultKind>` against the real, shipped allowlist hard-failed
   every single replay before this fix, regardless of which fault was named. Fixed by adding
   two new entries (`"http://localhost:8000/*fault=*"` / the `127.0.0.1` equivalent) with the
   same full action set as the bare entry, not navigate-only — confirmed live:
   `cua eval reliability --workflow lookup-member-balance --variation validation_error
   --variation no_such_member --repeats 2` now correctly reports `validation_error` (a no-op
   for this workflow) succeeding both repeats and `no_such_member` hard-failing both (this
   artifact declares no matching `known_outcome`), `overall_success_rate=0.50`.

## Cuts


- **Discovery-time secret redaction is not yet proactive** — see Safety's Known gap. The
  redaction pipeline itself already supports registering a value the moment it's known; what's
  missing is a way to declare a secret field *before* a run starts rather than after.
  **Status after the agent-harness upgrade's EXT-2 (pre-model redaction,
  `src/cua/evidence/redact.py::redact_inventory()`, `src/cua/discovery/loop.py`)**: still open,
  recorded here per that feature's spec instruction to state the outcome either way
  (research.md §3's "Secret-field-declared-before-discovery gap"). EXT-2 scrubs the
  *model-bound* element inventory (and resent reasoning history) through the same
  pattern/registered-secret rules `redact()` already applies everywhere else — it runs
  unconditionally on every step, regardless of whether a field will later be declared an input
  parameter at all, so it provides no new mechanism for pre-declaring a field as secret before
  a run starts. The two gaps are orthogonal: this one is about what gets *persisted* to
  evidence/artifacts before a binding exists; EXT-2 is about what gets *sent to the model*
  during the run. Closing EXT-2 did not, and could not, close this one.
- **`discovery/distill.py` built a step's checkpoint from the pre-parameterization action**
  (pre-existing bug, predates the agent-harness upgrade; found and fixed while writing EXT-3's
  integration test, `tests/integration/test_parameter_bindings_replay.py`). A `TypeAction`
  bound to `{member_id}` still got a `field_value_equals` checkpoint carrying the
  discovery-time literal (e.g. `"12345"`) — since `replay/executor.py::_substitute_condition()`
  only replaces a `{name}` placeholder it finds, never a bare literal, every subsequent replay
  with a *different* bound value would have kept checking the field against the *original*
  run's typed value forever, hard-failing. Fixed: `_step_from_decision()` now builds the
  checkpoint from the already-parameterized action.
- **A bound workflow's *later* steps can still auto-derive a checkpoint that doesn't
  generalize across different bound values** — found running `specs/002-agent-harness-upgrade/
  quickstart.md`'s EXT-3 scenario live end to end (T057), a narrower, structural residual of
  the bug above, not fully closed by that fix. The fix above makes the *typed field's own*
  `field_value_equals` checkpoint correctly parameter-aware. But the very next step (e.g. a
  "Search" click) gets its checkpoint auto-derived from `_distinctive_new_text()` — the
  longest element text present after the action but absent before it — and for a lookup-by-ID
  goal, that text is typically the *looked-up record's own data* (e.g. `"Member:\tJordan
  Rivera (ID 12345)"`), not a structural, parameter-invariant signal. Replaying the same
  artifact with `member_id=67890` lands on a page whose distinctive text is `"Casey Nguyen"`,
  not `"Jordan Rivera"` — the checkpoint never matches, and since the artifact declares no
  matching `known_outcome`, this escalates to a human (`unrecoverable_condition`), not a hard
  failure or a silent misreport. Not patched here: substring-replacing the bound literal
  inside the derived text (e.g. `"...ID {member_id}"`) would still leave the *name* portion
  record-specific, so it wouldn't actually generalize — the real fix needs a
  structural-vs-business-data distinction in checkpoint-signal selection, which is a
  meaningfully larger change than this phase's scope. Confirmed live: `tests/integration/
  test_parameter_bindings_replay.py` already works around exactly this by hand-crafting a
  genuinely generic observation marker (`"Member:"` alone, not the full record) rather than
  letting a real discovery run supply the distinctive text — that test proves the *binding
  plumbing* (action parameterization, `{name}` substitution, secret env-var resolution) is
  correct; it does not claim every auto-derived checkpoint generalizes. `quickstart.md`'s EXT-3
  section is updated to describe this honestly rather than imply unconditional success.
- **EXT-6's trace export is built but not wired into `cua discover`/`cua replay`** — a
  deliberate scope boundary, not an oversight: this P3/optional story's task list names only
  `src/cua/observability/otel_export.py` as a touched file (plan.md's Project Structure
  agrees), and the module is fully real and independently testable
  (`tests/unit/test_otel_export.py`) as specified. Wiring its `run_span`/`step_span`/
  `model_call_span` context managers around a real discovery/replay run — so a real run
  actually emits OTLP spans end to end — is the natural next step, left for whenever EXT-6 is
  actually needed by an operator (it is off by default either way).
- **`InstitutionOverride` cannot patch a step's literal `NavigateAction.url`** — only target
  signals, outcome detections, and (as of this phase) checkpoints/success condition. A
  second-institution replay must therefore serve the same routes on the same host:port as the
  first — realistic for two branded configs of one vendor product, not for institutions on
  genuinely different domains.
- **Risk classification is label-keyword-driven, not semantic** — a real, tested heuristic
  against this mock's actual markup, but a control whose accessible label uses no listed verb
  (e.g. a bare icon button) would be misclassified as safe. A broader semantic classifier is a
  natural extension, not built now.
- **The Groq LLM-provider fallback** (`discovery/groq_client.py`, `discovery/fallback_client.py`)
  is a deliberate, beyond-assignment-scope addition — maps to no requirement ID, never folded
  into the traceability table as if required. Added after manual testing hit both a transient
  Gemini `503` and an exhausted `429` free-tier quota in the same session; when `GROQ_API_KEY`
  is set, discovery wraps Gemini and a new Groq client behind the same `DiscoveryLLM` Protocol,
  sticky per run, triggered only by a genuine provider-level error after Gemini's own retry is
  exhausted — never a bare `except Exception`. Absent the key, behavior is unchanged. Full
  account, including three alternatives investigated and declined and two bugs the hardening
  itself introduced and fixed, is in `research.md`'s dated entries.
- **What's next with more time**: frame-aware `Observation.url` for finer allowlist
  granularity on frameset apps; a semantic risk classifier; proactive discovery-time secret
  declaration; `NavigateAction.url` override support.
