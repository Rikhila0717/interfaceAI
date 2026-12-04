# Tasks: Agent Harness Upgrade

**Input**: Design documents from `/specs/002-agent-harness-upgrade/`

**Prerequisites**: plan.md (required), spec.md (required for user stories), research.md,
data-model.md, contracts/

**Tests**: Included. The spec/plan explicitly require test-first treatment for several
load-bearing pieces (MCP contract tests pinning tool shapes — FR-012; hook chain tests, since
it now carries the safety path — Constitution VII; the crash-resume integration test; the
secret-handling tests for parameter bindings), so every user story below includes its tests.

**Organization**: Tasks are grouped by user story (matching `spec.md`'s US1–US8, each tagged
with its extension ID) to enable independent implementation and testing of each story.

**Traceability Gate** (Constitution Principle XI): `docs/requirements-traceability.md` was
re-read before generating this list. **None of these tasks map to an `R*`/`N*`/`D*` row** —
every task below belongs to one of this feature's declared extension IDs (`EXT-1` through
`EXT-6`, with `EXT-5` split `EXT-5a`/`EXT-5b`/`EXT-5c`), per `spec.md`'s Scope note and
`plan.md`'s Traceability Gate. No row in that table is touched, thinned, or reinterpreted by
this work; `docs/assignment.pdf`/`docs/assignment.md`/`docs/requirements-traceability.md`
remain untouched. The EXT IDs themselves are recorded in `/REPORT.md` instead (Phase 12,
T055), mirroring the Groq-fallback precedent already there.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1–US8, each mapping to one EXT ID)
- Include exact file paths in descriptions

## Path Conventions

Single project (per `plan.md`'s Structure Decision): `src/cua/`, `tests/` at repository root.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: New dependencies, new empty packages, test scaffolding.

- [X] T001 Add the `mcp` runtime dependency, the `cua[otel]` optional extra
  (`opentelemetry-sdk`, `opentelemetry-exporter-otlp`), and register a new `eval` pytest
  marker (excluded by default via `addopts = "-m 'not eval'"`) in `pyproject.toml`
- [X] T002 [P] Create new empty packages: `src/cua/mcp_server/__init__.py`,
  `src/cua/harness/__init__.py`, `src/cua/evals/__init__.py`,
  `src/cua/observability/__init__.py`
- [X] T003 [P] Create new test scaffolding: `tests/contract/mcp/__init__.py`,
  `tests/eval/__init__.py`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The one primitive shared by multiple stories (US1's MCP `replay_workflow` and
US3's `--resume`, both of which launch a browser and must respect the same "one run at a
time" guarantee — research.md §2).

**⚠️ CRITICAL**: No user story work in Phase 3 or Phase 6 should be considered complete until
this lands, though US2/US4/US5/US6/US7/US8 do not depend on it.

- [X] T004 [P] Write failing unit tests for the cross-process run lock — acquire, release,
  busy-on-second-acquire, stale-PID reclaim — in `tests/unit/test_run_lock.py`
- [X] T005 Implement `RunLockHolder` and `acquire_run_lock()`/`release_run_lock()` in
  `src/cua/control/run_lock.py` (research.md §2) — depends on T004

**Checkpoint**: Foundation ready — user story implementation can now begin.

---

## Phase 3: User Story 1 - AI assistant replays an approved workflow (Priority: P1) 🎯 MVP [EXT-1]

**Goal**: An MCP server exposing `list_workflows`/`replay_workflow`/`get_run_report`, under
the same safety checks as the CLI, with no secrets, no draft visibility, and typed busy/
needs-human outcomes.

**Independent Test**: Connect an MCP client, list workflows, replay one by name, fetch its
report by ID — all without touching discovery or the allowlist (spec.md US1).

### Tests for User Story 1

> Write first; confirm they fail before implementing.

- [X] T006 [P] [US1] Contract test for `list_workflows` (approved-only, draft invisible,
  schema shape) in `tests/contract/mcp/test_list_workflows.py`
- [X] T007 [P] [US1] Contract test for `replay_workflow` covering every case in
  `contracts/mcp-tools.md` (`success`, `business_outcome`, `hard_failure`, `busy`,
  `needs_human`, and every `refused` sub-case) in `tests/contract/mcp/test_replay_workflow.py`
- [X] T008 [P] [US1] Contract test for `get_run_report` (valid/invalid `run_id` pattern,
  path-containment guard, `needs_human`, `unknown`) in
  `tests/contract/mcp/test_get_run_report.py`
- [X] T009 [P] [US1] Extend `tests/boundary/test_determinism_boundary.py` to also scan
  `cua.mcp_server` against the existing `FORBIDDEN_PREFIXES` list
- [X] T010 [P] [US1] Unit test: a secret-flagged parameter supplied to `replay_workflow` is
  refused before any browser action and never echoed, in
  `tests/unit/test_mcp_secret_refusal.py`

### Implementation for User Story 1

- [X] T011 [P] [US1] Define the MCP tool I/O models (`WorkflowInputSummary`,
  `WorkflowSummary`, `ListWorkflowsResult`, `ReplayWorkflowRequest`/`Result`,
  `GetRunReportRequest`/`Result`) in `src/cua/mcp_server/models.py`
- [X] T012 [US1] Implement `list_workflows` in `src/cua/mcp_server/tools.py` (filters
  `FilesystemArtifactStore.list()` to `review_state == APPROVED` only) — depends on T011, T006
- [X] T013 [US1] Implement `replay_workflow` in `src/cua/mcp_server/tools.py` — validate
  params against `spec.input_parameters`, refuse any supplied `secret` param, acquire the
  run lock (T005), call `replay_capability()`, map its result plus `busy`/`needs_human` per
  `contracts/mcp-tools.md` — depends on T011, T005, T007, T010
- [X] T014 [US1] Implement `get_run_report` in `src/cua/mcp_server/tools.py` — `run_id`
  pattern validation, path-containment check, read `result.json`/evidence file refs (never
  raw bytes) — depends on T011, T008
- [X] T015 [US1] Assemble the `MCPServer` app registering all three tools in
  `src/cua/mcp_server/server.py` — depends on T012, T013, T014. **Correction found during
  implementation**: the installed `mcp` SDK is 2.x, where the plan's named class (`FastMCP`)
  was renamed to `MCPServer` upstream after the plan was written — same decorator-based API
  the plan asked for, just renamed. Recorded in `server.py`'s module docstring.
- [X] T016 [US1] Add the `cua mcp-serve` Typer command in `src/cua/cli/main.py` — depends on
  T015
- [X] T017 [US1] Wire `cua discover` and `cua replay` in `src/cua/cli/main.py` to
  acquire/release the run lock (T005) around their existing browser launch, with a clear
  busy message on failed acquisition — depends on T005
- [X] T018 [US1] Document the Claude Desktop JSON config block and the `claude mcp add`
  command for `cua mcp-serve` in `README.md` — depends on T016

**Checkpoint**: User Story 1 is fully functional and independently testable — this is the MVP.

---

## Phase 4: User Story 4, part 1 - Trajectory tool and pre-change baseline (Priority: P1) [EXT-5c]

**Goal**: Build the trajectory evaluator and capture the required pre-change baseline.

**⚠️ Sequencing note** (FR-027): this phase's final task (T023) **must complete before**
Phase 5 (US2/hooks) and Phase 6 (US3/checkpoint) implementation tasks land, so the baseline is
genuinely measured against the pre-change codebase. This is the one place in this task list
where story order is not purely priority-driven — it is mandated by the spec itself. The rest
of User Story 4 (the post-change comparison) resumes in Phase 7, after Phases 5 and 6.

**Independent Test**: Run `cua eval trajectory --runs 10` and get a report with
steps-to-goal median/spread, stop-reason distribution, goal-reached rate, and wasted-step
count (spec.md US4).

### Tests for User Story 4 (part 1)

- [X] T019 [P] [US4] Unit tests for wasted-step scoring (repeated action/target, or unchanged
  `state_hash`) against scripted `DiscoveryRun` fixtures, and for the offline scripted fake
  `DiscoveryLLM`'s determinism, in `tests/unit/test_trajectory_scoring.py`

### Implementation for User Story 4 (part 1)

- [X] T020 [P] [US4] Define `RunTrajectory`/`TrajectoryReport` models in
  `src/cua/evals/trajectory.py`
- [X] T021 [US4] Implement the scorer (median/p90 steps-to-goal, stop-reason distribution,
  goal-reached rate, wasted-step counting per research.md §7) and the `--offline` scripted
  fake `DiscoveryLLM` in `src/cua/evals/trajectory.py` — depends on T020, T019
- [X] T022 [US4] Add the `cua eval trajectory --goal --target-url --runs N [--offline]` Typer
  command in `src/cua/cli/main.py` — depends on T021. **Correction found during
  implementation**: the command also wires the same Gemini+Groq fallback chain `cua discover`
  uses (constructed fresh per run, since `FallbackLLMClient` is sticky-per-run by design) —
  an initial version used bare `LLMClient` only, which surfaced a raw `ServerError` on a real
  Gemini `503` instead of falling back, understating the real configured provider chain's
  resilience for a report meant to measure it.
- [X] T023 [US4] Run `cua eval trajectory --runs 10` (online, real provider) against the
  current, pre-hooks/pre-checkpoint codebase and commit the resulting baseline report under
  `evidence/evals/` — depends on T022. **Gates Phase 5 and Phase 6.** Baseline captured:
  `evidence/evals/trajectory-look-up-member-12345-and-read-their-curr-20261203T200439Z.{json,md}`
  — goal "look up member 12345 and read their current savings balance" against
  `http://localhost:8000/` (variant_a), 10/10 runs, `goal_reached_rate=0.80`,
  `steps_to_goal_median=2.0`, `steps_to_goal_p90=2.0`, `wasted_step_total=2`,
  `stop_reason_distribution={goal_reached: 8, dead_end: 2}`.

**Checkpoint**: Trajectory tool built, baseline captured — hook and checkpoint work may now
proceed.

---

## Phase 5: User Story 2 - Hooks guard every action (Priority: P1) [EXT-5a]

**Goal**: A pluggable, priority-ordered, fail-closed hook chain that the existing safety
check, redaction, and audit log run through — in both discovery and replay.

**Independent Test**: A deliberately-denying hook blocks an action in both discovery and
replay; a benign new hook changes nothing about existing order or loop/executor source
(spec.md US2).

### Tests for User Story 2

- [X] T024 [P] [US2] Unit tests for `HookChain`: ascending-priority execution order,
  registration-order tie-break at equal priority, a `Deny` blocking the action in both a
  discovery and a replay context, a raised exception treated as `Deny` (fail-closed), and a
  newly-registered no-op hook changing neither existing order nor requiring a loop/executor
  edit, in `tests/unit/test_harness_hooks.py`

### Implementation for User Story 2

- [X] T025 [US2] Define `HookDecision` (`Allow`/`Deny`), `HookContext`, the `ToolCallHook`
  Protocol, and `HookChain` in `src/cua/harness/hooks.py` — depends on T024
- [X] T026 [US2] Implement the built-in `SafetyHook`/`RedactionHook`/`AuditLogHook` as thin
  delegations to the existing `policy.authorize`, `evidence.redact`, and
  `EvidenceWriter.log_event`, with fixed default priorities 0/10/20, in
  `src/cua/harness/hooks.py` — depends on T025. **Correction found during implementation**:
  `RedactionHook`'s `pre()`/`post()` are a deliberate no-op, not a call to `evidence.redact()`
  — every write `AuditLogHook` (or anything else in this codebase) makes already passes
  through `redact()` unconditionally via `evidence/logging.py`'s structlog processor and
  `EvidenceWriter._write_json()`, so a second explicit call here would be a second
  implementation of the same guarantee (Constitution IV), not a stronger one. Documented in
  the class docstring.
- [X] T027 [US2] Wire `discovery/loop.py`'s existing `authorize(...)`/`log_event(...)` call
  sites through one `HookChain` instance (one-time rewiring; this is not what FR-018
  forbids — see research.md §4) — depends on T026. `run_discovery()` gained an optional
  `hook_chain` parameter (defaults to `build_default_hook_chain()`); `classify_risk()` is now
  called directly for the risky-action-confirmation step since `SafetyHook`'s Allow/Deny gate
  doesn't depend on risk classification.
- [X] T028 [US2] Wire `replay/executor.py`'s existing `authorize(...)`/`log_event(...)` call
  sites through the same `HookChain` pattern — depends on T026. `execute_step()` and
  `replay_capability()` both gained an optional `hook_chain` parameter, threaded through so
  one chain instance is shared across all steps of a run. Also gives replay its first
  generic per-action audit-log entry (`AuditLogHook`) — previously `execute_step()` had zero
  log events for an ordinary action, only for escalation/surface-unavailable paths.

**Checkpoint**: User Stories 1, 2, and 4-part-1 all independently functional.

---

## Phase 6: User Story 3 - Killed discovery resumes without repeating work (Priority: P1) [EXT-5b]

**Goal**: Crash-resumable discovery via an atomically-written, redacted checkpoint, with a
human-decision request on any UI-state mismatch at resume.

**Independent Test**: Kill a discovery run after ≥1 completed step; `--resume` finishes the
goal without re-executing that step (spec.md US3).

### Tests for User Story 3

- [X] T029 [P] [US3] Unit tests for `DiscoveryCheckpoint`: atomic write (temp file +
  `os.replace`), `redact()` applied before every write, and a `state_hash` mismatch on resume
  raising a human-decision request instead of proceeding, in
  `tests/unit/test_discovery_checkpoint.py`
- [X] T030 [P] [US3] Integration test: start a discovery run, `SIGKILL` it mid-run, resume
  it, and confirm no already-completed step is re-executed, in
  `tests/integration/test_discovery_crash_resume.py`

### Implementation for User Story 3

- [X] T031 [US3] Define `DiscoveryCheckpoint` and `save_checkpoint()`/`load_checkpoint()`
  (atomic write, redact-before-write) in `src/cua/discovery/checkpoint.py` — depends on T029
- [X] T032 [US3] Write a checkpoint after every completed step inside `run_discovery()`'s loop
  in `src/cua/discovery/loop.py` — depends on T031
- [X] T033 [US3] Implement the resume path: relaunch the adapter, navigate to the
  checkpoint's last URL, re-observe, compare `state_hash`, and either continue from
  `last_completed_step_index + 1` with restored history/budgets or escalate, in
  `src/cua/discovery/loop.py` — depends on T031, T032, T030
- [X] T034 [US3] Add `cua discover --resume RUN_ID` (mutually exclusive with
  `--goal`/`--target-url`/`--name`; acquires the run lock from T005) in
  `src/cua/cli/main.py` — depends on T033

**Checkpoint**: User Stories 1, 2, 3, and 4-part-1 all independently functional — every P1
item except the final trajectory comparison is complete.

---

## Phase 7: User Story 4, part 2 - Post-change trajectory comparison (Priority: P1) [EXT-5c]

**Goal**: Complete User Story 4 by measuring the same goal/target/N after the hook and
checkpoint changes have landed, and reporting the result honestly.

- [X] T035 [US4] Run `cua eval trajectory --runs 10` again — identical goal, target, and N
  to T023 — against the post-hooks/post-checkpoint codebase, and commit the comparison report
  under `evidence/evals/` — depends on T023, T027, T028, T032, T033. Comparison report:
  `evidence/evals/trajectory-look-up-member-12345-and-read-their-curr-20261204T005513Z.{json,md}`
  — `goal_reached_rate=1.00`, `steps_to_goal_median=2.0`, `steps_to_goal_p90=2.0`,
  `wasted_step_total=0`.
- [X] T036 [US4] Write the before/after comparison into `/REPORT.md`, citing both reports by
  path and stating the result honestly regardless of direction (FR-028) — depends on T035.
  See `/REPORT.md` "Agent harness upgrade: trajectory evaluation (EXT-5c, FR-025/027/028)".

**Checkpoint**: All four P1 stories (US1–US4) fully complete and independently verified.

---

## Phase 8: User Story 5 - Sensitive page content scrubbed before the model sees it (Priority: P2) [EXT-2]

**Goal**: Redact the model-bound observation inventory (and resent reasoning history) through
the existing `redact()` function, without affecting live target resolution, and report a
per-run redacted-field count.

**Independent Test**: A known sensitive value on the page never appears in what's sent to the
model; the run still reaches its goal; the summary reports a redacted-field count > 0 (spec.md
US5).

### Tests for User Story 5

- [X] T037 [P] [US5] Unit tests: `redact_inventory()` redacts `text`/`value`/
  `accessible_name` but leaves `ref`/`role`/`frame_path` untouched; a discovery run (fake
  `DiscoveryLLM`) against a page with a registered-secret/PII-pattern value still reaches
  `goal_reached` with `redacted_field_count > 0`; a later step's resent `history_summary`
  does not contain a prior step's raw sensitive `reasoning` text, in
  `tests/unit/test_pre_model_redaction.py`

### Implementation for User Story 5

- [X] T038 [US5] Implement `redact_inventory(serialized: list[dict]) -> tuple[list[dict],
  int]` in `src/cua/evidence/redact.py`, built on the existing `redact()` (research.md §3) —
  depends on T037
- [X] T039 [US5] Call `redact_inventory()` on the serialized inventory immediately before the
  `llm_client.decide(...)` call, and redact each `DiscoveryDecision.reasoning` string before
  it enters `_bounded_history_summary()`, in `src/cua/discovery/loop.py` — depends on T038.
  **Correction found during implementation**: `discovery/loop.py`'s call alone cannot be what
  actually keeps sensitive text out of the real Gemini/Groq prompt — the `DiscoveryLLM`
  Protocol's `decide(elements=...)` must keep receiving the *unredacted* `ObservedElement`
  list (research.md §3 explicitly requires this, so `resolve_target()`/`current_value()`
  inside `decide()` keep working), and `decide()` builds its own prompt-bound serialized copy
  internally via `serialize_inventory()` — a second, independent call from `loop.py` has no
  way to reach that internal copy without changing the Protocol (explicitly rejected in
  research.md). The real fix: `llm_client.py`'s and `groq_client.py`'s `decide()` each now
  call `redact_inventory(serialize_inventory(elements))` themselves when building the prompt
  text (one real choke point, `redact()`, called from three places — loop.py for the count,
  both clients for actual protection — never a second rule set). `loop.py`'s own call (right
  before `decide()`, as specced) recomputes the identical, deterministic redaction purely to
  obtain the FR-031 count. History-summary redaction is applied to the whole joined
  `_bounded_history_summary()` string via plain `redact()`, not per-`DiscoveryDecision`
  field — same protective effect, no per-field threading needed.
- [X] T040 [US5] Accumulate and report the redacted-field count in the run summary
  (`result.json` and a log event) in `src/cua/discovery/loop.py`/`src/cua/cli/main.py` —
  depends on T039. Added `DiscoveryRun.redacted_field_count` (`discovery/models.py`) to carry
  the total out of `run_discovery()`.
- [X] T041 [US5] Record the still-open discovery-time-secret-declaration gap's status in
  `/REPORT.md` Cuts, per the spec's instruction to record the outcome either way — depends on
  T039

**Checkpoint**: User Story 5 independently functional.

---

## Phase 9: User Story 6 - Discovered workflow saved with inputs instead of baked-in values (Priority: P2) [EXT-3]

**Goal**: CLI surface (`--bind`/`--bindings-file`) for the operator-supplied parameter
bindings `distill()` already accepts, with secret bindings naming an environment variable,
never a literal.

**Independent Test**: One discovery saved with a bound input, replayed twice with two
different values, succeeding both times with the expected different results (spec.md US6).

### Tests for User Story 6

- [X] T042 [P] [US6] Unit tests: `--bind NAME=VALUE[:type]` and `--bindings-file` YAML parse
  into `ParameterBinding`s; a secret binding whose value is not a valid environment-variable
  name is rejected; the secret literal never reaches the saved YAML, the log, the checkpoint,
  or (by construction) shell history, in `tests/unit/test_parameter_bindings_cli.py`
- [X] T043 [P] [US6] Integration test: one discovery run, saved with one non-secret and one
  secret binding, replayed twice with two different non-secret values, both succeeding with
  different results, in `tests/integration/test_parameter_bindings_replay.py`.
  **Correction found during implementation**: writing this test surfaced a real,
  pre-existing bug in `discovery/distill.py` (predates this feature) — `_step_from_decision()`
  built each step's `CheckpointCondition` from the *raw*, pre-parameterization action, so a
  `TypeAction` bound to `{member_id}` still got a `field_value_equals` checkpoint carrying the
  discovery-time literal (e.g. `"12345"`), never the `{member_id}` placeholder. Since
  `replay/executor.py::_substitute_condition()` only replaces a `{name}` placeholder it finds
  — never a bare literal — every subsequent replay with a *different* bound value would have
  kept checking the field against the *original* run's typed value forever, failing with a
  hard failure. Fixed by building the checkpoint from the already-parameterized action
  instead (see `distill.py`'s updated docstring/comment on `_step_from_decision`). Also: an
  `<input type=button>`'s rendered label is exposed only via `ObservedElement.accessible_name`
  by `PlaywrightAdapter`, never `attributes["text"]` — a `text_present` checkpoint built on a
  button's label would never match live; the test's generic cross-member checkpoint marker
  uses a `cell`'s `innerText` ("Member:") instead, confirmed against real
  `PlaywrightAdapter.observe()` output.

### Implementation for User Story 6

- [X] T044 [US6] Define the `ParameterBinding` model and `--bind`/`--bindings-file` parsing in
  `src/cua/cli/main.py` — depends on T042
- [X] T045 [US6] Wire parsed bindings into `distill()`'s existing `input_parameters`/
  `parameter_bindings` arguments inside `cli/main.py`'s `discover()` command — depends on
  T044, T043

**Checkpoint**: User Story 6 independently functional.

---

## Phase 10: User Story 7 - Reliability measured across UI variations, without a model (Priority: P2) [EXT-4]

**Goal**: A model-free command replaying approved workflows across named UI variations,
reporting success/business-outcome/hard-failure breakdowns and exactly which variations were
tried.

**Independent Test**: ≥2 workflows × ≥2 variations × ≥2 repeats, report breaks down
overall/per-workflow/per-variation and can be made to fail via threshold (spec.md US7).

### Tests for User Story 7

- [X] T046 [P] [US7] Unit tests: `ReliabilityReport` aggregation (overall/per-workflow/
  per-variation counts, success-rate math) against scripted `ReplayResult`s; a variation that
  cannot be constructed is omitted from `variations_tried`, never silently counted, in
  `tests/unit/test_reliability_report.py`
- [X] T047 [P] [US7] Integration test: `cua eval reliability` against ≥2 approved workflows ×
  ≥2 variations × ≥2 repeats, including one run with a threshold set above the measured rate
  to force a non-zero exit, in `tests/integration/test_reliability_against_variants.py`.
  Exercises `run_reliability_matrix()` (the function the CLI command wraps) with a real
  `replay_fn` against a real browser/live mock server — the same helper-function-level
  testing convention already used for every other "CLI" test in this codebase (e.g.
  `test_confirm_risky_action_cli.py`), not a spawned `cua` subprocess.

### Implementation for User Story 7

- [X] T048 [P] [US7] Define `UIVariation`/`WorkflowOutcomeCounts`/`ReliabilityReport` models
  in `src/cua/evals/reliability.py`
- [X] T049 [US7] Implement the replay matrix runner (workflows × variations × repeats,
  combining `InstitutionOverride` + `FaultKind` per research.md §6, importing only `replay/`
  and `mock_target/`) in `src/cua/evals/reliability.py` — depends on T048, T046. The runner
  takes a caller-supplied `replay_fn` (the actual browser/adapter lifecycle lives in
  `cli/main.py`, mirroring `evals/trajectory.py`'s established seam) — a `FaultKind` variation
  is scoped by appending `?fault=` to the entry step's `NavigateAction.url` (the mock server's
  own existing session-cookie convention, `mock_target/app.py::_resolve_fault`), never a
  second fault-injection mechanism. `(success + business_outcome) / total` is the measured
  success rate — a business outcome is a classified, expected resolution, not a failure
  (Constitution VI), a decision recorded in `/REPORT.md`.
- [X] T050 [US7] Implement the JSON+Markdown report writer under `evidence/evals/` in
  `src/cua/evals/reliability.py` — depends on T049
- [X] T051 [US7] Add the `cua eval reliability --workflow --variation --repeats --threshold
  --out` Typer command in `src/cua/cli/main.py` — depends on T050, T047. Refuses any
  `--workflow` whose current version is not `APPROVED` (Phase 10's own Goal: "replaying
  approved workflows"), before any browser action.

**Checkpoint**: User Story 7 independently functional — P2 complete.

---

## Phase 11: User Story 8 - Step-level traces exportable for external tracing tools (Priority: P3, optional) [EXT-6]

**Goal**: An off-by-default, redacted OTLP trace export alongside the unchanged local evidence
log.

**Independent Test**: Export disabled by default produces no traffic; enabled, it exports
redacted spans with cost/latency without changing `log.jsonl` (spec.md US8).

### Tests for User Story 8

- [X] T052 [P] [US8] Unit tests: export disabled (default) produces zero OTLP calls and an
  unchanged `log.jsonl`; every span attribute — including a deliberately sensitive value — is
  passed through `redact()` before being set, in `tests/unit/test_otel_export.py`

### Implementation for User Story 8

- [X] T053 [P] [US8] Add the `cua[otel]` wiring and `TraceExportSettings` in
  `src/cua/observability/otel_export.py` — depends on T001
- [X] T054 [US8] Implement run/step/model-call span emission (OpenTelemetry GenAI semantic
  convention attributes plus a namespaced cost attribute) as a passive subscriber alongside
  `EvidenceWriter.log_event()`, gated by the settings flag, in
  `src/cua/observability/otel_export.py` — depends on T053, T052.
  **Correction found during implementation**: this module has zero coupling to
  `EvidenceWriter` — it never writes to `log.jsonl` either way, so "alongside" is satisfied
  by construction (enabling/disabling it cannot change what the existing structured log
  records, FR-041) rather than by a literal shared call site. `opentelemetry` imports are
  deferred into `TraceExporter.__init__`'s enabled branch (and further into
  `model_call_span()` for the GenAI semconv module), so constructing or using a *disabled*
  `TraceExporter`, or merely importing this module, needs the `cua[otel]` extra installed
  not at all. `TracerProvider`'s span processor is swappable (`span_exporter` constructor
  param) so tests assert against a real, synchronous, in-memory exporter — never a live OTLP
  network call. This P3/optional story's own scope is the module itself, independently
  testable per spec.md US8's Independent Test; wiring its span context managers around a
  real `cua discover`/`cua replay` run is a natural, documented extension point, not built
  now (no task here names `discovery/loop.py`/`replay/executor.py`/`cli/main.py` as a touched
  file, and plan.md's Project Structure lists only `observability/` for EXT-6).

**Checkpoint**: All eight user stories independently functional.

---

## Phase 12: Polish & Cross-Cutting Concerns

**Purpose**: Documentation and final verification across all stories.

- [X] T055 [P] Add `EXT-1` through `EXT-6` declared-extension entries to `/REPORT.md`
  (Architecture and/or Cuts, as appropriate per entry), mirroring the existing Groq-fallback
  precedent. See `/REPORT.md` "Agent harness upgrade: declared extensions (EXT-1 through
  EXT-6)".
- [X] T056 [P] Update `README.md` with the full agent-harness demo path (connect an
  assistant, run a reliability eval, resume a killed discovery). See README.md's new "Agent
  harness" section and updated Command reference/Project layout.
- [X] T057 Run `quickstart.md` end-to-end and fix any drift between it and actual CLI/MCP
  behavior. Ran EXT-1 (MCP, via the passing contract-test suite), EXT-3 (`--bind`, live
  discovery + two-value replay), and EXT-4 (`eval reliability`) live against the real `cua`
  CLI, the real mock server, and the real shipped `config/allowlist.yaml`. Found and fixed
  two real, pre-existing-adjacent bugs in the process (see `/REPORT.md` Cuts): (1)
  `discovery/distill.py` not parameterizing a step's checkpoint (already fixed in Phase 9,
  confirmed live here); (2) `config/allowlist.yaml`'s exact-match frameset entry refusing
  every action for an entire `?fault=`-suffixed session, not just the first navigate —
  `cua eval reliability --variation <any FaultKind>` hard-failed unconditionally against the
  shipped config before this fix. `quickstart.md`'s EXT-3 section updated to describe the
  remaining, narrower auto-derived-checkpoint limitation honestly rather than imply
  unconditional success.
- [X] T058 `mypy --strict` and `ruff` clean across every new/modified file. Verified across
  the full `src/`/`tests/` trees (105 source files): `mypy --strict` and `ruff check` both
  clean; `pytest -m "not eval"` 215 passed.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies.
- **Foundational (Phase 2)**: Depends on Setup. Blocks Phase 3 (US1) and Phase 6 (US3).
- **Phase 3 (US1)**: Depends on Foundational (needs the run lock). Independent of all other
  stories otherwise — the MVP.
- **Phase 4 (US4 part 1)**: Independent of Foundational/US1. **Must complete (specifically
  T023) before Phase 5 and Phase 6 begin their implementation tasks** — this is a spec-mandated
  exception to normal story independence (FR-027).
- **Phase 5 (US2)**: Depends on Phase 4 part 1 (T023) per the sequencing note above. Otherwise
  independent of US1/US3/US4.
- **Phase 6 (US3)**: Depends on Phase 4 part 1 (T023) per the sequencing note above, and on
  Foundational (needs the run lock). Otherwise independent of US1/US2.
- **Phase 7 (US4 part 2)**: Depends on Phase 4 part 1, Phase 5, and Phase 6 all being complete
  (it measures the combined effect of both).
- **Phases 8–10 (US5, US6, US7)**: Each independent of every other story, including the P1
  stories — may be done in any order, or in parallel by different people, any time after
  Setup.
- **Phase 11 (US8)**: Independent of every other story; optional/P3.
- **Phase 12 (Polish)**: Depends on all desired stories being complete.

### Parallel Opportunities

- All Setup tasks marked [P] can run in parallel.
- T004 (Foundational test) can start immediately; T005 depends on it.
- Once Foundational is done, US1 (Phase 3) and US4-part-1 (Phase 4) can proceed in parallel.
- US5, US6, US7, and US8 can all proceed in parallel with each other and with US1, at any
  point after Setup — none of them depend on the run lock, the hook chain, or the checkpoint.
- Within each story, every test task against a distinct file is marked [P]; model-definition
  tasks against a distinct file are marked [P]; implementation tasks that share a file (e.g.
  the three `mcp_server/tools.py` functions, or the two `cli/main.py` edits within one story)
  are intentionally left unmarked and sequenced.

## Parallel Example: User Story 1

```bash
# Tests (different files):
Task: "Contract test for list_workflows in tests/contract/mcp/test_list_workflows.py"
Task: "Contract test for replay_workflow in tests/contract/mcp/test_replay_workflow.py"
Task: "Contract test for get_run_report in tests/contract/mcp/test_get_run_report.py"
Task: "Extend tests/boundary/test_determinism_boundary.py for cua.mcp_server"
Task: "Unit test for secret-param refusal in tests/unit/test_mcp_secret_refusal.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1 (Setup) and Phase 2 (Foundational — the run lock).
2. Complete Phase 3 (User Story 1).
3. **STOP and VALIDATE**: connect an MCP client and run the EXT-1 quickstart scenario
   independently.
4. This is a deliverable, demoable increment on its own — Claude Desktop/Claude Code can
   already list and replay approved workflows safely.

### Incremental Delivery

1. Setup + Foundational → MVP-ready foundation.
2. US1 → validate → demo (assistant access works).
3. US4 part 1 → capture the pre-change baseline (required before US2/US3 land).
4. US2 → US3 (either order, or in parallel) → validate each independently.
5. US4 part 2 → the honest before/after trajectory comparison, closing out all of P1.
6. US5, US6, US7 → validate each independently, any order, any time after Setup (P2 complete).
7. US8 (optional, P3) whenever desired.
8. Polish.

### Parallel Team Strategy

Once Foundational is done: one developer can take US1, another US4-part-1 (the baseline must
land before a third developer starts US2 or a fourth starts US3), while others pick up US5/
US6/US7/US8 immediately in parallel with everything else, since none of those four depend on
anything but Setup.

---

## Notes

- [P] tasks touch different files with no completion-order dependency between them.
- [Story] label maps each task to its user story (and that story's EXT ID) for traceability.
- The US4-split (Phase 4 / Phase 7) is the one deliberate exception to "stories are
  independently orderable" in this feature — it is required by FR-027, not a design choice
  made for this task list.
- Verify each story's tests fail before implementing against them.
- Commit after each task or logical group.
- Stop at any checkpoint to validate a story independently before continuing.
