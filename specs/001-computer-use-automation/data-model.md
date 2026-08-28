# Phase 1 Data Model: Computer-Use Automation for Legacy Back-Office Applications

Every model below is a Pydantic v2 `BaseModel` (or a `typing.Protocol` where noted). This is
the concrete shape of the spec's Key Entities section, using the model names fixed by the plan
input. Field lists are the contract; exact Python types are chosen at implementation time but
must not weaken what's stated here (e.g., "non-empty ordered list," "discriminated union").

## Perception

### `ObservedElement`

One element on screen as perceived through the accessibility-first pipeline.

| Field | Type | Notes |
|---|---|---|
| `frame_path` | `list[str]` | Ordered frame/iframe chain from top document to this element (FR-004: frames/iframes traversed) |
| `role` | `str` | Accessibility role |
| `accessible_name` | `str \| None` | From the accessibility tree |
| `bounds` | `BoundingBox` | From targeted DOM introspection |
| `attributes` | `dict[str, str]` | Raw attributes available for locator-signal derivation (id, name, text, position) — never used to smuggle untyped data past a boundary; consumed only by `TargetDescriptor` signal derivation |

### `Observation`

The full perceived state at one point in a run.

| Field | Type | Notes |
|---|---|---|
| `run_id` | `str` | |
| `step_index` | `int` | |
| `url` | `str` | |
| `elements` | `list[ObservedElement]` | |
| `screenshot_ref` | `str` | Path/ref to the PNG, written through the evidence writer (FR-004: visual snapshot as supporting context, never primary) |
| `state_hash` | `str` | Deterministic hash of the semantic content (role+name+frame_path+text per element), used by the dead-end detector (FR-003) and drift/no-progress comparisons — **not** a hash of the screenshot |
| `captured_at` | `datetime` | |

## Actions

### `Action` (closed discriminated union)

Tagged by `kind`: `click | type | select | navigate | key_press | wait | read`. Every variant
carries a `TargetDescriptor` (except `navigate`, which carries a URL, and `wait`, which carries
a bound). No raw Playwright call type ever crosses this boundary (Constitution I/III).

| Field | Type | Notes |
|---|---|---|
| `kind` | `Literal[...]` | Discriminator |
| `target` | `TargetDescriptor \| None` | Required for click/type/select/key_press/read |
| `value` | `str \| None` | Text for `type`, option for `select`, key name for `key_press` |
| `url` | `str \| None` | For `navigate` |
| `wait_for` | `WaitCondition \| None` | For `wait` (bounded — see RecoveryPolicy budgets) |

### `ActionResult`

| Field | Type | Notes |
|---|---|---|
| `action` | `Action` | The action attempted |
| `resolved_signal` | `TargetSignal \| None` | Which of `target.signals` actually matched (FR-020) |
| `is_drift` | `bool` | True if a lower-priority signal matched (FR-021) |
| `succeeded` | `bool` | |
| `post_observation` | `Observation` | Re-observed state immediately after the action — never assumed (FR-022) |
| `error` | `str \| None` | Present only if `succeeded` is `False` |

## Target identification

### `TargetSignal`

One independent identifying signal for a control.

| Field | Type | Notes |
|---|---|---|
| `kind` | `Literal["accessible_name", "role_and_text", "dom_id", "frame_relative_position", "css_fallback", ...]` | Extensible closed set |
| `value` | `str` | |
| `robustness_rank` | `int` | Lower = tried first (FR-008) |

### `TargetDescriptor`

| Field | Type | Notes |
|---|---|---|
| `label` | `str` | Human-readable description for artifact reviewers (FR-015) |
| `signals` | `list[TargetSignal]` (min length 2) | Ordered by `robustness_rank` (FR-008) |
| `frame_path` | `list[str]` | Frame chain to search within |

## Capability artifact

### `Checkpoint`

| Field | Type | Notes |
|---|---|---|
| `description` | `str` | Human-readable (FR-011) |
| `condition` | `CheckpointCondition` | Structured, evaluable condition against an `Observation` (e.g., element with signal X present, URL matches pattern) — never a free-text assertion the replay executor has to interpret loosely |

### `OutcomeSignature`

A named business outcome (FR-012).

| Field | Type | Notes |
|---|---|---|
| `code` | `str` | Stable identifier, e.g. `MEMBER_NOT_FOUND` |
| `description` | `str` | On-screen state that indicates it |
| `detection` | `CheckpointCondition` | Same structured-condition type as `Checkpoint` |

### `RecoveryPolicy`

Bounded, safe-to-apply handling for a runtime condition (FR-013, FR-025).

| Field | Type | Notes |
|---|---|---|
| `trigger` | `CheckpointCondition` | What condition activates this policy |
| `action` | `Action` | What to do (e.g., dismiss interstitial, wait-and-retry) |
| `max_attempts` | `int` | Bounded budget — exhausting it becomes a hard failure (FR-025), never infinite retry |
| `backoff_seconds` | `float \| None` | For wait/retry policies |

### `StepSpec`

One ordered step in a capability (FR-007).

| Field | Type | Notes |
|---|---|---|
| `index` | `int` | |
| `action_template` | `Action` | May reference input-parameter placeholders |
| `checkpoint` | `Checkpoint` | Verified before proceeding (FR-011, FR-022) |
| `human_confirmed_when_recorded` | `bool` | Required to be `True` before this step's risk classification (if risky) may run unattended in an approved artifact (FR-030) |

`distill.py` always emits `steps[0]` as a synthetic entry step (`NavigateAction(url=
DiscoveryRun.target_entry_point)`) — the deterministic first navigate `run_discovery()`
performs before its decision loop starts is never itself a `DiscoveryDecision`, so without
this every distilled artifact would have no step telling replay where to start (found via a
real discovery run — `evidence/runs/discover-5545f083/` — the first one produced before this
existed left `replay/executor.py` observing `about:blank`). Every model-decided step is
shifted to index 1+.

### `InputParamSpec` / `OutputFieldSpec`

| Field | Type | Notes |
|---|---|---|
| `name` | `str` | |
| `type` | `Literal["string","int","bool","enum", ...]` | |
| `required` | `bool` | |
| `validation` | `ValidationRule \| None` | e.g. regex, min/max, enum values (FR-009) |
| `secret` | `bool` | If `True`, value is never written unredacted anywhere (FR-031); artifacts reference it symbolically |
| `description` | `str` | |
| `source` | `TargetDescriptor \| None` | **`OutputFieldSpec` only**, added during US2 implementation: where on screen to re-read this output's value during replay. Without it, replay could only return the stale value observed at discovery time — never built for `InputParamSpec`, which has no notion of an on-screen source. |

### `CapabilitySpec`

The capability artifact itself (FR-006, FR-014, FR-016, FR-017, FR-018, FR-048, FR-049).

| Field | Type | Notes |
|---|---|---|
| `name` | `str` | Human-chosen, stable lookup key (spec Clarification Q1); shared across versions |
| `version` | `int` | Monotonic per `name` (spec Clarification Q3) |
| `schema_version` | `str` | Artifact schema version, independent of `version` |
| `content_hash` | `str` | Hash of the canonicalized artifact content |
| `review_state` | `Literal["draft", "approved"]` | Set to `approved` only via the explicit operator-console action (FR-048); never automatic |
| `source_application` | `str` | Which target app |
| `source_application_version` | `str` | Which variant/version recorded against (FR-014) |
| `goal_description` | `str` | The natural-language goal this capability satisfies |
| `steps` | `list[StepSpec]` (non-empty, ordered) | |
| `input_parameters` | `list[InputParamSpec]` | |
| `outputs` | `list[OutputFieldSpec]` | |
| `success_condition` | `Checkpoint` | Overall success (FR-011) |
| `known_outcomes` | `list[OutcomeSignature]` | (FR-012) |
| `recovery_policies` | `list[RecoveryPolicy]` | (FR-013) |
| `created_at` | `datetime` | |
| `approved_at` | `datetime \| None` | |
| `approved_by` | `str \| None` | Operator identifier/note |

**State transitions**: `draft → approved` (only via FR-048's explicit console action, one-way
per version — a new discovery run creates a new `draft` version rather than un-approving an
existing one). `review_state` is per-`(name, version)`; multiple versions under the same `name`
can coexist, but only one is "current approved" at a time (the most recently approved), and
replay resolves to that version unless the caller pins a specific `version`.

### `InstitutionOverride`

(FR-018, User Story 5)

| Field | Type | Notes |
|---|---|---|
| `applies_to_name` | `str` | Which `CapabilitySpec.name` this overrides |
| `institution_id` | `str` | Which variant this override is for |
| `target_overrides` | `dict[str, list[TargetSignal]]` | Keyed by `StepSpec.index` (or a stable target label) → replacement signal list |
| `outcome_overrides` | `dict[str, CheckpointCondition]` | Keyed by `OutcomeSignature.code` → replacement detection condition |
| `checkpoint_overrides` | `dict[str, CheckpointCondition]` | Keyed by `StepSpec.index` → replacement `Checkpoint.condition`. A deliberate extension beyond FR-018's literal text ("control targets or business-outcome definitions"), added once `distill.py` started building real, content-based checkpoints instead of a `<frameset>`-app-trivial `url_matches` — a content-based checkpoint is exactly as institution-specific as an outcome's `text_present` detection, the same free-text-matching gap FR-018 already carves `outcome_overrides` out for (see `/REPORT.md` Heterogeneity & multi-tenant). |
| `success_condition_override` | `CheckpointCondition \| None` | Replacement for `CapabilitySpec.success_condition.condition` wholesale — same rationale as `checkpoint_overrides`, one per artifact so no key. |

## Discovery

### `DiscoveryDecision`

One recorded model decision (FR-005).

| Field | Type | Notes |
|---|---|---|
| `step_index` | `int` | |
| `observation` | `Observation` | What the model saw before deciding (pre-action state) |
| `chosen_action` | `Action` | What it decided |
| `reasoning` | `str` | Stated reasoning — becomes part of the recorded `Checkpoint` for this step |
| `post_observation` | `Observation` | The re-observed state immediately after the action (from `ActionResult.post_observation`), added during US1 implementation — this, not `observation`, is what a step's `Checkpoint.condition` is derived from; a condition built from the pre-action state would be tautologically always-true |
| `succeeded` | `bool` | Whether the action itself reported success (from `ActionResult.succeeded`) |
| `expected_postcondition` | `str` | Also becomes part of the recorded `Checkpoint` |
| `provider` | `str` | Which `DiscoveryLLM` implementation produced this decision — e.g. `"gemini"` or `"groq"`. Added for the LLM-provider-fallback addition (beyond assignment scope, no requirement ID — see research.md): lets a reviewer see exactly when and why a run fell back, strengthening the existing structured-log requirement (FR-032/R5.1) rather than adding new scope. Always `"gemini"` until `GROQ_API_KEY` is set and a fallback actually occurs. |
| `model` | `str` | The concrete model ID that produced this decision (e.g. `"gemini-flash-latest"`, `"openai/gpt-oss-120b"`) — narrower than `provider`, since either provider's model choice can itself change (see the dated model-ID re-pin entries in research.md). |

### `DiscoveryRun`

| Field | Type | Notes |
|---|---|---|
| `run_id` | `str` | |
| `goal` | `str` | |
| `target_entry_point` | `str` | |
| `decisions` | `list[DiscoveryDecision]` | |
| `stop_reason` | `Literal["goal_reached","step_budget","timeout","dead_end","policy_refused","human_aborted","surface_unavailable","llm_unavailable"]` | (FR-003; `policy_refused` added during US1 implementation — the model's chosen action failed `authorize()`, e.g. outside the allowlist. Distinct from `dead_end`: a single refusal, not a repeated-no-progress pattern. Exercised by User Story 3's independent test. `human_aborted` added during User Story 4 — the operator chose to stop a `dead_end` escalation cleanly rather than resume/fail. `surface_unavailable` added beyond-assignment-scope-work-adjacent, found live: `SurfaceAdapter.observe()`/`act()` raising `SurfaceUnavailableError` — the surface itself (e.g. a closed browser) is gone, not just a failed action — is now a clean stop instead of an uncaught crash; see research.md's dated entry and `docs/requirements-traceability.md` R1.3. `llm_unavailable` added the same way for the LLM side of the seam — `LLMUnavailableError` raised when `GroqLLMClient` exhausts every retry against a rate-limited account; see research.md's 2026-08-24 dated entry.) |
| `resulting_artifact_ref` | `str \| None` | Set only if `stop_reason == "goal_reached"` |
| `finish_summary` | `str \| None` | Set only if `stop_reason == "goal_reached"` — the model's own stated summary of what it accomplished, from the `finish_goal` tool call (see `discovery/llm_client.py`) |
| `declared_output_sources` | `dict[str, TargetDescriptor]` | Set only if `stop_reason == "goal_reached"` — for each declared output, WHERE on screen the model pointed (an `element_ref` from the inventory, resolved into a real `TargetDescriptor` the same way action targets are). `discovery/distill.py` uses this to populate `OutputFieldSpec.source` so replay can re-read the value live, not just replay the discovery-time snapshot. Renamed/reshaped from an earlier `declared_outputs: dict[str, str]` (raw values only) once it became clear replay had no way to re-extract a value with no source reference — see R3.4. |
| `declared_output_values` | `dict[str, str]` | The value observed at each output's location *at discovery time* — informational/evidence only (e.g. for the CLI's post-discovery summary); replay never trusts this, it always re-reads live via `declared_output_sources`. |

## Replay

### `ReplayRequest`

| Field | Type | Notes |
|---|---|---|
| `capability_name` | `str` | |
| `capability_version` | `int \| None` | `None` = resolve to current approved |
| `institution_id` | `str \| None` | Selects an `InstitutionOverride` if present |
| `parameters` | `dict[str, Any]` | Validated against `input_parameters` before execution begins |

### `ReplayResult` (discriminated union — Constitution VI)

Exactly one of three shapes, tagged by `status`:

| `status` | Fields | Notes |
|---|---|---|
| `"success"` | `outputs: dict[str, Any]`, `drift_warnings: list[DriftWarning]` | (FR-023) |
| `"business_outcome"` | `code: str`, `description: str` | Never reported as a failure (FR-024) |
| `"hard_failure"` | `failed_step_index: int`, `expected: str`, `observed: str`, `error: str` | (FR-026) |

`DriftWarning`: `{ step_index, expected_signal_rank, matched_signal_rank }`.

## Policy

### `PolicyDecision`

| Field | Type | Notes |
|---|---|---|
| `action` | `Action` | The candidate action |
| `allowed` | `bool` | (FR-027) |
| `risk_class` | `Literal["safe_reversible","risky_irreversible"]` | (FR-028) |
| `reason` | `str` | Why allowed/denied — becomes evidence |

## Escalation and control

### `InterventionRequest`

(FR-034, FR-035)

| Field | Type | Notes |
|---|---|---|
| `run_id` | `str` | |
| `capability_name_or_goal` | `str` | |
| `step_index` | `int` | |
| `observation` | `Observation` | Includes `screenshot_ref` |
| `reason` | `Literal["no_progress","unrecoverable_condition","risky_step_needs_confirmation"]` | |
| `reason_detail` | `str` | |
| `raised_at` | `datetime` | |

### `ControlLease`

(FR-037, FR-038)

| Field | Type | Notes |
|---|---|---|
| `session_id` | `str` | |
| `holder` | `Literal["agent","human"]` | Exactly one at any time |
| `acquired_at` | `datetime` | |
| `human_note` | `str \| None` | Set on hand-back (FR-040) |
| `pre_handoff_observation_ref` | `str \| None` | For the before/after comparison (FR-040) |
| `post_handoff_observation_ref` | `str \| None` | |

The surface adapter's action methods check `ControlLease.holder` and refuse to act if it is not
`"agent"` (FR-037) — this is the enforcement point, not merely a status field.

## Protocols (typing.Protocol, not Pydantic models)

- **`SurfaceAdapter`**: `observe() -> Observation`, `act(action: Action) -> ActionResult`,
  implemented by `PlaywrightAdapter` (real) and `DesktopAdapter` (documented, unimplemented
  seam — Constitution III).
- **`LLMClient`**: `decide(observation, goal, history) -> DiscoveryDecision`-shaping response;
  implemented once against the `google-genai` SDK; imported only from `discovery/`.
- **`ArtifactStore`**: `save(spec) -> None`, `load(name, version|None) -> CapabilitySpec`,
  `list() -> list[CapabilitySpec]`, `approve(name, version) -> None`; implemented once against
  the filesystem/YAML; PostgreSQL/object storage are the documented, unbuilt production upgrade
  path behind this same Protocol (Constitution IX).

## Relationships

```text
CapabilitySpec (name, version) ──has many──> StepSpec ──has one──> Checkpoint
CapabilitySpec ──has many──> OutcomeSignature
CapabilitySpec ──has many──> RecoveryPolicy
CapabilitySpec ──has many──> InputParamSpec / OutputFieldSpec
InstitutionOverride ──applies_to──> CapabilitySpec (by name)
DiscoveryRun ──has many──> DiscoveryDecision ──produces (on success)──> CapabilitySpec (draft, v1 or v+1)
ReplayRequest ──resolves──> CapabilitySpec (+ optional InstitutionOverride) ──executes via──> replay/executor
replay/executor ──produces──> ReplayResult
Any Action (discovery or replay) ──authorized by──> PolicyDecision (single authorize() choke point)
Any write to log/artifact/evidence ──passes through──> redact() (single choke point)
Stuck discovery or replay ──raises──> InterventionRequest ──resolved via──> ControlLease transfer
```
