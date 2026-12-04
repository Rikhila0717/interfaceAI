# Phase 1 Data Model: Agent Harness Upgrade

Every model below is a frozen pydantic v2 `BaseModel` (`ConfigDict(frozen=True)`) or a
`typing.Protocol`, matching Constitution Principle I. Entities already defined elsewhere in the
codebase (`CapabilitySpec`, `InputParamSpec`, `Observation`, `ReplayResult` and its three
members, `InterventionRequest`, `ControlLease`, `DiscoveryRun`/`DiscoveryDecision`) are reused
by reference, never redefined.

## EXT-5a — Harness hooks

```text
HookDecision = Allow | Deny
class Allow(BaseModel): pass
class Deny(BaseModel):
    reason: str

class HookContext(BaseModel):
    """Everything a hook needs without reaching into loop/executor internals."""
    run_id: str
    mode: Literal["discovery", "replay"]
    step_index: int
    current_url: str

class ToolCallHook(Protocol):
    name: str
    priority: int   # ascending = earlier; built-ins: SAFETY=0, REDACTION=10, AUDIT_LOG=20
    def pre(self, action: Action, context: HookContext) -> HookDecision: ...
    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None: ...

class HookChain:
    def register(self, hook: ToolCallHook) -> None: ...
    def run_pre(self, action: Action, context: HookContext) -> HookDecision: ...
    def run_post(self, action: Action, result: ActionResult | None, context: HookContext) -> None: ...
```

**Validation rules**: `priority` has no uniqueness constraint (ties broken by registration
order, per spec Clarifications). `run_pre()` returns the *first* `Deny` encountered in
ascending-priority order and stops evaluating remaining hooks for that action (fail-fast,
fail-closed — FR-016/FR-019). An exception raised by any hook's `pre()`/`post()` is caught by
`HookChain` and converted to `Deny(reason=f"hook {hook.name!r} raised: {exc}")` for `pre()`, or
logged-and-swallowed for `post()` (a `post` hook cannot retroactively un-take an action that
already happened; it can only fail to observe it, which must never crash the run — FR-019
applies to blocking future action, not to erasing a past one).

**Relationships**: The three built-in hooks (`SafetyHook`, `RedactionHook`, `AuditLogHook`) each
wrap exactly one existing function (`policy.authorize`, `evidence.redact`,
`EvidenceWriter.log_event`) — no new logic lives in the hook itself. `discovery/loop.py` and
`replay/executor.py` each hold one `HookChain` instance, constructed with the three built-ins
pre-registered.

## EXT-5b — Discovery checkpoint (resume state)

```text
class DiscoveryCheckpoint(BaseModel):
    run_id: str
    goal: str
    target_entry_point: str
    last_completed_step_index: int
    last_observation_url: str
    last_state_hash: str
    recent_decisions: list[DiscoveryDecision]   # bounded, same HISTORY_WINDOW as prompting
    remaining_max_steps: int
    remaining_timeout_seconds: float
    paused_seconds: float
    pending_intervention_run_id: str | None      # cross-reference only; intervention.json is still the source of truth
    checkpointed_at: datetime
```

**Validation rules**: Written only after `redact()` is applied to the full payload (mirrors
`EvidenceWriter._write_json`'s existing pattern) — no field may contain a value equal to or
containing a registered secret or a credential/PII-pattern match (Constitution V). Written via
temp-file-plus-`os.replace()` — readers never observe a partially-written file.

**State transitions**: `active` (being written after each step) → `stale-on-crash` (last
successful write, process gone) → `resumed` (loaded, UI state reconciled, deleted or
superseded by the next step's write) → `abandoned` (explicitly discarded by the operator,
e.g. `cua discover --resume` declining to proceed after a human-decision escalation). A
checkpoint is never partially applied — resume either fully restores (`last_completed_step_index
+ 1` onward, with budgets and history intact) or escalates to a human; there is no partial/
best-effort resume path.

**Relationships**: Lives at `evidence/runs/<run_id>/checkpoint.json`, a sibling of the existing
`log.jsonl`/`result.json`/`lease.json`/`intervention.json` — same directory, same
`EvidenceWriter.run_dir`, no new base path introduced.

## EXT-1 — Run lock (cross-process busy enforcement)

```text
class RunLockHolder(BaseModel):
    pid: int
    run_id: str
    acquired_at: datetime
```

Not itself exposed over any API — an implementation-internal coordination file at
`evidence/.active_run.lock`. **State transitions**: `absent` → `held` (on acquire) → `absent`
(on release, normal or crash-detected-stale). A stale lock (owning `pid` no longer a live
process) is reclaimed by the next acquirer rather than left blocking forever.

## EXT-1 — MCP tool contracts

```text
class WorkflowInputSummary(BaseModel):
    name: str
    type: Literal["string", "int", "bool", "enum"]
    required: bool
    secret: bool
    description: str

class WorkflowSummary(BaseModel):
    name: str
    version: int
    description: str              # spec's goal_description
    inputs: list[WorkflowInputSummary]

class ListWorkflowsResult(BaseModel):
    workflows: list[WorkflowSummary]   # APPROVED only (FR-005) — draft versions never appear

class ReplayWorkflowRequest(BaseModel):
    name: str
    params: dict[str, str] = {}        # non-secret values only; a secret-flagged name here is a refusal, not a pass-through

class ReplayWorkflowResult(BaseModel):
    """Discriminated by `status`; mirrors `ReplayResult` plus two harness-level outcomes."""
    status: Literal[
        "success", "business_outcome", "hard_failure", "busy", "needs_human", "refused"
    ]
    # success
    outputs: dict[str, str] | None = None
    drift_warnings: list[DriftWarning] | None = None
    # business_outcome
    code: str | None = None
    description: str | None = None
    # hard_failure
    failed_step_index: int | None = None
    expected: str | None = None
    observed: str | None = None
    error: str | None = None
    # busy
    # (no extra fields — status alone is the signal)
    # needs_human
    run_id: str | None = None
    console_url: str | None = None   # e.g. "http://127.0.0.1:8100/interventions/{run_id}"
    # refused (unknown/draft workflow, secret param supplied, allowlist/risk refusal, bad params)
    refusal_reason: str | None = None

class GetRunReportRequest(BaseModel):
    run_id: str   # validated against ^[a-z]+-[0-9a-f]{8}$ before any path is touched

class GetRunReportResult(BaseModel):
    run_id: str
    status: Literal["success", "business_outcome", "hard_failure", "needs_human", "unknown"]
    redacted_field_count: int | None = None
    result_summary: dict[str, str] | None = None   # already-redacted result.json content, not raw bytes
    evidence_refs: list[str] = []                   # file paths/URLs, never embedded bytes
    console_url: str | None = None                  # present when status == "needs_human"
```

**Validation rules**: `ReplayWorkflowRequest.params` keys not present in the target
`CapabilitySpec.input_parameters` are a `refused` result (FR per Edge Cases: "input the
workflow does not declare"). Any key whose matching `InputParamSpec.secret` is `true` is a
`refused` result before any browser action (FR-007/FR-008). `GetRunReportRequest.run_id`
failing its pattern check, or whose resolved path escapes `evidence/runs/`, is a `refused`
result, never a filesystem error leaking a path.

**Relationships**: `ReplayWorkflowResult`'s `success`/`business_outcome`/`hard_failure` fields
are populated by converting the existing `ReplayResult` union 1:1 — no new business logic, a
pure mapping. `needs_human` is populated from `LeaseStore.get_intervention(run_id)` being
non-`None` after `replay_capability()` returns control to the caller mid-run (i.e., the run is
still parked waiting on `wait_for_resolution()` in another context — see EXT-1 tool
implementation note in `contracts/mcp-tools.md`).

## EXT-3 — Parameter bindings (CLI surface)

```text
class ParameterBinding(BaseModel):
    name: str
    value: str          # literal for non-secret; an ENVIRONMENT VARIABLE NAME for secret
    type: Literal["string", "int", "bool", "enum"] = "string"
    secret: bool = False
```

Parsed from repeatable `--bind NAME=VALUE[:type]` CLI tokens and/or a `--bindings-file`
YAML list of the same shape; converted into the `input_parameters: list[InputParamSpec]` and
`parameter_bindings: dict[str, str]` arguments `discovery/distill.py::distill()` already
accepts. **Validation rule**: if `secret=True`, `value` MUST be a valid environment variable
name (not checked for existence here — existence is checked at replay time, per the existing
`_resolve_secret_parameters` behavior) and MUST NOT be the literal secret.

## EXT-4 — Reliability report

```text
class UIVariation(BaseModel):
    variation_id: str                         # e.g. "variant_b+validation_error"
    institution_override: str | None = None   # e.g. "variant_b", or None for native
    fault: FaultKind = "none"                 # reuses the existing mock_target FaultKind
    seed: int | None = None                   # for any randomized ordering, if used

class WorkflowOutcomeCounts(BaseModel):
    success: int = 0
    business_outcome: int = 0
    hard_failure: int = 0

class ReliabilityReport(BaseModel):
    generated_at: datetime
    threshold: float
    repeats_per_combination: int
    workflows: list[str]                       # names actually replayed
    variations_tried: list[UIVariation]         # exact set actually exercised — never implied-but-untried
    overall: WorkflowOutcomeCounts
    by_workflow: dict[str, WorkflowOutcomeCounts]
    by_variation: dict[str, WorkflowOutcomeCounts]   # keyed by UIVariation.variation_id
    overall_success_rate: float
    passed_threshold: bool
```

**Validation rule**: `variations_tried` MUST equal exactly the variations the command actually
ran (if a variation could not be constructed in the current environment, it is omitted here,
never silently counted as attempted — FR-039, the spec's resolved Edge Case).

## EXT-5c — Trajectory report

```text
class RunTrajectory(BaseModel):
    run_id: str
    stop_reason: StopReason          # the existing discovery StopReason literal, unchanged
    step_count: int
    wasted_step_count: int
    goal_reached: bool

class TrajectoryReport(BaseModel):
    goal: str
    target_entry_point: str
    generated_at: datetime
    offline: bool                     # whether a scripted fake LLM was used (CI mode) — never true for a baseline/comparison report
    runs: list[RunTrajectory]
    steps_to_goal_median: float
    steps_to_goal_p90: float
    stop_reason_distribution: dict[str, int]
    goal_reached_rate: float
    wasted_step_total: int
```

**Validation rule**: `len(runs) >= 10` for any report cited in a before/after claim (FR-025's
`N >= 10`; a smaller `offline`-mode run used only to exercise the scorer in CI is not itself
citable as a baseline or comparison — `offline=True` reports are excluded from before/after
claims by convention, not by a hard runtime check).

## EXT-6 — Trace export (optional)

```text
class TraceExportSettings(BaseModel):
    enabled: bool = False             # off by default (FR-040)
    otlp_endpoint: str | None = None

class ModelCallSpanAttributes(BaseModel):
    model: str
    provider: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float
    estimated_cost_usd: float | None = None
```

All string-valued attributes on every span (run/step/model-call) pass through `redact()`
before being set — no attribute is exempt (FR-042). Export never alters what
`EvidenceWriter` writes locally (FR-041) — the OTel exporter is a passive, additional
subscriber to the same events `EvidenceWriter.log_event()` already receives, not a
replacement for it.
