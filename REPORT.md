# Report

## Architecture

The system has three phases sharing one perception/action seam. `SurfaceAdapter`
(`surface/protocol.py`) — `observe() -> Observation`, `act(Action) -> ActionResult` — is the
only interface `discovery/` and `replay/` ever depend on; `PlaywrightAdapter` is the one real
implementation (accessibility-tree-first, screenshot as supporting context only, per FR-004),
and `DesktopAdapter` is a second, typed, documented-but-unimplemented Protocol conformer
proving the seam generalizes beyond browsers.

1. **Discovery** (`discovery/loop.py`): an observe → decide → act loop against
   `DiscoveryLLM` (a Protocol `LLMClient` satisfies structurally — the only module allowed to
   import `google.genai`). Every candidate action passes through `authorize()`
   (`policy/engine.py`) before it reaches the adapter; a risky/irreversible one additionally
   pauses for interactive human confirmation (FR-029). Stops on goal-reached, step-budget,
   timeout, a genuine dead-end escalation (User Story 4), or a policy refusal.
2. **Distillation** (`discovery/distill.py`): a successful run becomes a draft `CapabilitySpec`
   — steps, ranked target signals, checkpoints derived from the model's own stated
   postconditions, and (where declared) parameterized/secret-redacted action values. Never the
   raw model transcript (FR-006).
3. **Replay** (`replay/executor.py`): `replay_capability()` resolves each target through the
   locator ladder (`replay/resolver.py`), authorizes every action through the same
   `authorize()` choke point, verifies every checkpoint before proceeding, and classifies any
   failure via `replay/classify.py` into exactly one of a known business outcome, a bounded
   recovery, or — if neither matches and an operator console is available — a live human
   escalation (User Story 4) before finally reporting a hard failure.

Four choke points recur through all three phases, each with exactly one implementation, never
duplicated: `authorize()` (policy), `redact()` (evidence/secrets), `ControlLease`/
`require_holder()` (who may act right now), and `ArtifactStore` (the filesystem is the
database — Constitution IX; PostgreSQL/object storage are a documented, unbuilt upgrade path
behind the same Protocol).

## Artifact schema

A `CapabilitySpec` (`artifact/models.py`) is a contract, not a step list: ordered `StepSpec`s
(each an `Action` template plus a structured `Checkpoint`, never a free-text assertion),
typed `InputParamSpec`s (with `secret: bool` and optional `ValidationRule`), typed
`OutputFieldSpec`s (each carrying a `source: TargetDescriptor` so replay re-reads the *live*
value, not a discovery-time snapshot — added mid-build once it became clear replay had no way
to re-extract a value with no source reference, see R3.4), an overall `success_condition`,
declared `known_outcomes` (each a stable code plus a detection condition), and bounded
`recovery_policies`. Every target is a `TargetDescriptor` with **at least two** independent
`TargetSignal`s, ranked by `robustness_rank` — the schema itself forbids a single-fragile-
selector artifact via `Field(min_length=2)`, not just a convention.

Every artifact carries `schema_version`, a `content_hash` the store recomputes itself (never
trusting a caller-supplied hash), and a `review_state` (`draft`/`approved`) reachable at
`approved` only through the operator console's or CLI's explicit approval action — never
automatically (FR-048). A new discovery run under an existing name is always a new draft
version, never an overwrite (FR-049); replay resolves to the current approved version unless a
caller pins one. `artifact/schema_export.py` exports the corresponding JSON Schema
(`artifact/schema/capability.schema.json`) so the contract is machine-checkable outside Python
too.

## Determinism & error handling

**The determinism boundary is enforced, not just documented.**
`tests/boundary/test_determinism_boundary.py` statically parses every module's imports and
fails the build if `replay/` transitively imports `discovery/` or `google.genai` — verified to
actually catch a violation, not merely present. Every replay in this repo's test suite and
every live demo ran with `GEMINI_API_KEY` unset.

**Every replay result is exactly one of three shapes** (`ReplaySuccess`/
`ReplayBusinessOutcome`/`ReplayHardFailure`), never an unclassified exception —
`tests/integration/test_replay_faults.py` exercises all six injected mock-console faults and
asserts this live. `replay/classify.py` is the single place that turns a checkpoint failure
into a known business outcome (declared per-artifact, prioritized over recovery), a bounded
recovery retry, or — the residual case — either an immediate hard failure or a live human
escalation, depending on whether an operator console (`--institution`-independent) is wired in.

**Locator resolution never guesses.** `replay/resolver.py` tries a target's signals in
robustness order; the first unambiguous match wins, a match via a lower-ranked signal is
flagged `DriftWarning` (not a failure — proven live in the cross-institution demo, where a
relabeled button still resolved via its `role_and_text` fallback), and a signal matching more
than one element is a hard stop, never a silent pick.

**Safety and determinism compose, not layer.** A risky/irreversible step's replay gate
(`classify_risk()` + the `human_confirmed_when_recorded`/`review_state==approved` check in
`replay_capability()`) and the allowlist (`authorize()`) are independent — live-verified that
an approved, human-confirmed risky step is *still* refused if the allowlist excludes it, i.e.
neither mechanism can be worked around via the other.

**The first genuine end-to-end discovery-then-replay run (Polish phase) found two real bugs
no synthetic test caught, because every earlier test hand-authored its `CapabilitySpec`.**
(1) `distill()` never recorded the deterministic entry navigate `run_discovery()` performs
before its decision loop — every real artifact was missing its own starting point, leaving
replay observing `about:blank`; fixed by always emitting it as `steps[0]` (see data-model.md).
(2) A declared output's source failing to resolve returned an immediate `ReplayHardFailure`
without ever consulting `lease_store` — the one unrecoverable-condition path Phase 6 didn't
wire to escalation; fixed to match the other two. Both are committed in
`evidence/runs/discover-5545f083/` (before doesn't exist) and
`evidence/runs/replay-e9c02bee/` (after — a real escalation via a real, separately-running
console, resolved with `fail` and a note). Separately: because this mock is a `<frameset>`
app, the top-level URL never changes, so every `url_matches` checkpoint `distill()` produces
is trivially true — a pre-existing, already-documented Cut, not new, but this run is the first
concrete evidence of its consequence (target resolution, authorization, and output extraction
remain the real signals; see Artifact schema and Cuts).

## Heterogeneity & multi-tenant

`SurfaceAdapter` separates *how you perceive/act* from *the recorded flow* — `discovery/` and
`replay/` see only `Observation`/`Action`/`ActionResult`, never a Playwright type.
`surface/desktop_adapter.py` is a second, real, typed Protocol conformer (raising
`NotImplementedError` with a concrete description of what a production build would drive, not
a bare stub) proving the seam generalizes beyond browsers. `InstitutionOverride`
(`artifact/override.py`, spec FR-018) is the analogous seam on the artifact side: a small YAML
file, colocated with the capability it patches, that touches only
`steps[*].action_template.target.signals` and `known_outcomes[*].detection` — step order,
parameters, outputs, and success condition are provably untouched
(`test_institution_override.py`). No re-recording, no code change.

**Live testing on the shipped `variant_b` mock console (9 templates: different branding,
labels, layout, identical routes) produced a narrower, more honest finding than "overrides
handle all UI differences."** Replaying the artifact recorded against `variant_a`: a relabeled
search button ("Search" → "Find Member") needed **no** override — the locator ladder fell
through to its `role_and_text` fallback (the only button on the page) and resolved it anyway,
reported as a `DriftWarning`, not a failure. A reworded not-found message **did** need one:
`text_present` outcome detection is an exact substring match with no ladder/fallback of its
own. Replayed without `--institution variant_b`, the artifact's `NO_SUCH_MEMBER` detection
never matched and the run correctly escalated (unclassified, not a silent misclassification);
replayed *with* it, `outcome_overrides` supplied the matching text and the run correctly
reported `business outcome NO_SUCH_MEMBER` (exit 2). Overrides matter exactly where the
drift-tolerant multi-signal design has no equivalent — free-text matching — not everywhere
branding differs.

## Escalation & handoff

A stuck `cua discover`/`cua replay` process and a separately-running `cua serve-console`
process each hold their own `LeaseStore` (`control/lease.py`) pointed at the same `evidence/`
directory — `raise_intervention()`/`resume()`/`abort()`/`fail()` write small JSON files
(`lease.json`, `intervention.json`, `resolution.json`); `wait_for_resolution()` polls. No
database, no queue, no websocket, consistent with the brief's exclusion of "scaling
infrastructure." Live-verified: a real `cua replay` process genuinely blocked on a real
intervention; a real, separately-started console listed it (`GET /interventions`), served a
real screenshot of the stuck page, and a `POST .../resume` (separately, `/abort`) genuinely
woke the blocked process back up. The console never touches the live browser — per its design
brief, "it coordinates the lease, it does not proxy pixels" — a human resolves an intervention
by operating that *same, already-open* window directly (R6.3).

**Resume re-verifies; it never blindly continues (FR-039).** Both `discovery/loop.py` and
`replay/executor.py::_escalate_unrecoverable()` re-observe the surface immediately upon
resume and log a `handoff_before_after` event pairing it with the pre-handoff ref (R6.5). For
replay this is exactly retrying the failed step — which surfaced a genuine finding during live
testing: if the failed step's own side effect already changed the page (e.g. a search that ran
and redrew the page as "not found"), resuming without truly fixing anything re-escalates with
a *different* observed error (the retried step's target no longer resolves), not a false
success. Correct, safe behavior; a capability author who wants idempotent recovery here should
express it as a `RecoveryPolicy` rather than relying on manual resume.

Abort/fail, for replay, both surface as `ReplayHardFailure` (the documented three-shape
`ReplayResult`, no fourth invented) distinguished by the `error` prefix
(`"aborted by operator: ..."` vs. `"operator marked failed: ..."`); for discovery, abort is
the new `human_aborted` `StopReason` and fail reports the *original* stuck reason rather than
inventing one. `PlaywrightAdapter.act()` is the single enforcement point for
`ControlLease.holder` (R6.7) — `ControlError`, never silently folded into a normal action
failure.

## Safety

The allowlist (`policy/engine.py::authorize()`, FR-027/028) is default-deny and
destination+action-kind scoped. The shipped `config/allowlist.yaml` permits browsing/filling
the mock console but excludes `click` on `/members/*/new-sub-account` — the only click there
is the irreversible "Submit." Live-verified: a replay of an *approved*, *human-confirmed*
Submit step is still refused by the allowlist — the allowlist and the risk gate are
independent layers, neither substitutes for the other. `authorize()` allows an action if *any*
matching entry permits the kind (additive, not "most specific wins"), which has a real
consequence documented in the config's header: a broad `/members/*` entry would silently leak
`click` into the sub-account path too (fnmatch's `*` crosses `/`), so the shipped config
anchors the bare member-detail entry to exactly five digits instead.

Risk classification (`policy/risk.py::classify_risk()`, FR-028) matches a target's accessible
label against a narrow list of committing verbs (submit/confirm/approve/transfer/withdraw/
delete/remove/close/pay/send); `read`/`navigate`/`wait` are always `safe_reversible`
unconditionally. A risky action pauses discovery for an explicit human decision
(`tests/unit/test_discovery_confirmation.py`; refusal, not silent approval, when no confirmer
is available) and may run unattended in replay only if `human_confirmed_when_recorded` *and*
`review_state == approved` both hold (`tests/unit/test_risky_step_refusal.py`, all three
combinations).

Secrets never reach artifacts or evidence (FR-031). At replay, a `secret: true` parameter's
CLI value is an environment-variable *name*, never the literal; `_resolve_secret_parameters()`
resolves it from `os.environ` just-in-time and registers it with `redact()` before any write
can happen — `register_secret_value()` means `EvidenceWriter` and the structlog pipeline both
redact it with no call-site changes (`tests/unit/test_secret_parameters.py`, a real
`os.environ` round-trip). At distillation, an operator-supplied `parameter_bindings` map
replaces a matching literal with a `"{name}"` reference before the artifact is ever saved
(`tests/unit/test_distill_secret_bindings.py`). **Known gap**: `parameter_bindings` is
supplied *after* the run, but `run_discovery()` writes evidence live, *during* the run — a
secret typed during discovery can already be flushed unredacted before distillation happens.
Closing this needs declaring secret fields *before* the run starts (a future
`--secret-field NAME=ENV_VAR` flag); not built this phase — see Cuts.

## Cuts

- **D8 (public git repository) is outstanding and cannot be completed by this assistant
  unilaterally.** `origin` (github.com/Rikhila0717/interfaceAI) is configured, but `main` has
  never been pushed; hosting the repository publicly and pushing to it is an action for the
  repository owner, not something taken without explicit authorization. Every other
  deliverable (D1–D7) is committed and evidenced.
- **Per-step checkpoints are structural (post-action URL), not semantic, and this mock is a
  `<frameset>` app where the top-level URL never changes.** `distill.py::_step_from_decision()`
  deliberately builds each `Checkpoint` from `url_matches(post_observation.url)` — precise for
  page-to-page flows, but on this specific app every checkpoint it produces (including the
  overall `success_condition`) is trivially true, since frame-internal navigation never
  changes `Observation.url`. The real, concrete evidence of this: the genuine artifact at
  `evidence/example-artifact/lookup-member-balance-v1.yaml` has two structurally-vacuous
  checkpoints. This does not make replay meaningless — locator resolution, `authorize()`, and
  declared-output extraction (`OutputFieldSpec.source`) are all still real signals that
  genuinely fail when something is wrong, which is why the exceptional-state replay evidence
  (`evidence/runs/replay-e9c02bee/`) still correctly detected and escalated a fault with zero
  per-step checkpoints ever failing. Richer, element/text-based checkpoint inference is a
  natural extension, not built now.
- **Discovery-time secret redaction is not yet proactive.** `distill()` guarantees a secret
  value never ends up *in the saved artifact*, and `replay_capability()` guarantees the same
  for *replay* evidence — both real and tested. What is **not** yet built: redacting a secret
  value from the *discovery run's own* evidence, written live before the operator has told the
  system which field was secret. The fix is a `cua discover --secret-field` declaration made
  up front, not after the fact; deferred as a CLI-surface addition, not a redaction-pipeline
  gap (the pipeline itself — `register_secret_value()` — already supports registering a value
  the moment it's known, from any caller). Traceability: R4.4/FR-031 remain marked ☑ for what
  is genuinely enforced (artifacts, replay evidence); this specific residual gap is called out
  here rather than folded into that row as if fully closed.
- **`InstitutionOverride` cannot patch a step's literal `NavigateAction.url`** — only
  `target_overrides` (signal lists) and `outcome_overrides` (detection conditions), per
  data-model.md's schema. This means a recorded artifact's second-institution replay must
  serve the same routes on the same host:port as the first (a realistic assumption for two
  branded configurations of one vendor product, not for institutions on genuinely different
  domains — see `quickstart.md` step 7). Extending overrides to patch `NavigateAction.url`
  is a natural next step, not built now.
- **Risk classification is label-keyword-driven, not semantic.** `policy/risk.py::classify_risk()`
  matches a fixed list of committing verbs against a control's accessible label. This is
  real and tested against the shipped mock's actual markup, but it is a narrow heuristic, not
  a general-purpose intent classifier — a control whose accessible label doesn't use one of
  the listed verbs (e.g. a plain icon button with no text) would be misclassified as safe. A
  broader semantic classifier is a natural extension, not built now, consistent with
  Constitution IX (no abstraction beyond what a requirement demands).
- **The Groq LLM-provider fallback (`discovery/groq_client.py`, `discovery/fallback_client.py`)
  is a deliberate, beyond-assignment-scope addition — it maps to no requirement ID in
  `docs/requirements-traceability.md`, the same way the capability-catalog stretch goal is
  handled, and was never folded into R1.2's row as if the brief required it.** It was added
  after repeated manual testing hit both a transient Gemini `503` (server overloaded) and a
  fully-exhausted `429` free-tier quota in the same session — a real operational-resilience
  gap, not a hypothetical one. When `GROQ_API_KEY` is set, `cua discover` wraps the existing
  Gemini `LLMClient` and a new `GroqLLMClient` (`meta-llama/llama-4-scout-17b-16e-instruct`,
  chosen over the `openai/gpt-oss-*` family specifically for vision support, since the system
  sends a screenshot as supporting context per FR-004) in a `FallbackLLMClient`, all three
  satisfying the same `DiscoveryLLM` Protocol — `discovery/loop.py` and
  `cli/main.py::discover()` needed no changes to their call sites. Fallback is STICKY per run
  (once Gemini fails once, the rest of that run stays on Groq) and triggers only on a genuine
  `google.genai.errors.ServerError`/`ClientError` — after Gemini's own internal
  `tenacity`-based retry is already exhausted — never a bare `except Exception`, so a bug in
  our own code is never silently rerouted and masked. Absent `GROQ_API_KEY`, `cua discover`
  behaves exactly as it did before this addition. Constitution Principle II was amended to
  v1.2.0 first, generalizing its forbidden-import enforcement from naming `google.genai`
  specifically to any LLM provider SDK, since `discovery/` now genuinely has two. Verified by
  `tests/unit/test_fallback_client.py` (five cases: falls back on a real `ServerError`,
  stickiness across later calls, primary used throughout when it never fails, `FinishDecision`
  carries `provider`/`model` through a fallback, and a non-provider exception is never
  swallowed) plus the full existing suite and `mypy --strict`/`ruff check`, all passing.
