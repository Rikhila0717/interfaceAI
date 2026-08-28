---

description: "Task list for Computer-Use Automation for Legacy Back-Office Applications"
---

# Tasks: Computer-Use Automation for Legacy Back-Office Applications

**Input**: Design documents from `/specs/001-computer-use-automation/`

**Prerequisites**: plan.md (required), spec.md (required for user stories), research.md,
data-model.md, contracts/

**Tests**: Constitution Principle VII mandates failing-tests-first for six specific
load-bearing components (artifact schema, locator resolution ladder, policy engine,
redactor, outcome/recovery classifier, control-transfer state machine) plus Constitution
Principle II's import-boundary test and the fault-matrix integration test. Those are
included below at exactly the points those components are built. No other test tasks are
added beyond what the constitution mandates (Constitution IX: appropriate simplicity).

**Traceability Gate** (Constitution Principle XI): Re-read `docs/requirements-traceability.md`
before generating tasks below. Each phase checkpoint cites the requirement IDs (R\*, N\*, D\*)
it satisfies, using the tags already established in `plan.md`'s Traceability Gate. As each
phase completes, update `docs/requirements-traceability.md`'s Status column and
"Where satisfied" evidence — cite the file/module that satisfies each row — as part of that
same work, not retroactively. A phase is not done while a row it claims is unevidenced.
`docs/assignment.pdf` / `docs/assignment.md` are read-only ground truth; if a task below would
conflict with the brief, the brief wins and this task list is corrected.

**Organization**: Tasks are grouped by user story (from spec.md, P1/P1/P2/P2/P3) to enable
independent implementation and testing of each story.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: Which user story this task belongs to (US1–US5)
- Every task lists an exact file path. Package layout and file names are fixed by
  `plan.md`'s Project Structure — do not deviate from them.

## Path Conventions

Single project, per `plan.md`: `src/cua/` and `tests/` at repository root.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Project initialization per `plan.md`'s Project Structure.

- [X] T001 Create the `src/cua/` package skeleton (empty `__init__.py` in `surface/`,
  `artifact/`, `policy/`, `evidence/`, `control/`, `discovery/`, `discovery/prompts/`,
  `replay/`, `console/`, `console/templates/`, `mock_target/`, `mock_target/templates/`,
  `mock_target/templates/variant_a/`, `mock_target/templates/variant_b/`, `cli/`, `config/`)
  and the `tests/unit/`, `tests/integration/`, `tests/boundary/` tree, exactly matching
  `plan.md`'s Project Structure.
- [X] T002 Initialize the `uv` project: `pyproject.toml` declaring Python 3.11+ and the
  dependency set from `plan.md` Technical Context (pydantic, playwright, google-genai, fastapi,
  uvicorn, jinja2, typer, rich, pydantic-settings, structlog, pyyaml; dev deps pytest,
  pytest-asyncio, mypy, ruff); run `uv sync` then `uv run playwright install chromium`.
- [X] T003 [P] Configure `mypy --strict` in `pyproject.toml` (`[tool.mypy]`).
- [X] T004 [P] Configure `ruff` lint + format rules in `pyproject.toml` (`[tool.ruff]`).
- [X] T005 [P] Add GitHub Actions CI workflow in `.github/workflows/ci.yml` running
  `mypy --strict`, `ruff check`, and `pytest`.
- [X] T006 [P] Create `/.env.example` documenting `GEMINI_API_KEY` (placeholder only, no
  real value) and any allowlist-config path variable.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core infrastructure every user story depends on — the typed perception/action
seam, the artifact schema, the policy choke point, redaction-before-write, and the mock
target application itself. **No user story work can begin until this phase is complete.**
Satisfies R1.4, R1.5, R2.1–R2.8, R4.1, R4.2, R4.4, R7.1, N2 at the infrastructure level (the
*behavioral* depth of R4.3/R4.4 is completed in US3; see that phase).

- [X] T007 [P] Define `SurfaceAdapter` Protocol, `Observation`, `ObservedElement`,
  `BoundingBox`, the closed `Action` discriminated union, `ActionResult`, `TargetSignal`,
  `TargetDescriptor` in `src/cua/surface/protocol.py` per `data-model.md`.
- [X] T008 Implement `PlaywrightAdapter` (Chromium headed, accessibility-tree-first
  `observe()`, targeted DOM introspection for frame structure/bounds, PNG screenshot capture,
  frame/iframe traversal with `frame_path` per element, `Action` union execution) in
  `src/cua/surface/playwright_adapter.py` (depends on T007).
- [X] T009 [P] Implement the documented, unimplemented `DesktopAdapter` seam — a real typed
  class against the same `SurfaceAdapter` Protocol that raises `NotImplementedError` with a
  clear docstring explaining what a production implementation would drive (platform
  accessibility APIs), never a bare `pass` or TODO — in `src/cua/surface/desktop_adapter.py`
  (depends on T007).
- [X] T010 Define `CapabilitySpec`, `StepSpec`, `Checkpoint`, `CheckpointCondition`,
  `OutcomeSignature`, `RecoveryPolicy`, `InputParamSpec`, `OutputFieldSpec`, and the
  draft/approved review-state enum in `src/cua/artifact/models.py` per `data-model.md`.
- [X] T011 Write the failing artifact schema round-trip test (serialize a `CapabilitySpec` to
  YAML, deserialize, assert equality; assert schema/content-hash/review-state fields survive)
  in `tests/unit/test_artifact_schema.py` (depends on T010; MUST fail before T012).
- [X] T012 Implement `ArtifactStore` Protocol + filesystem implementation (`save`, `load`,
  `list`, `approve`; YAML files under `capabilities/<name>/vN.yaml`; new-draft-version-on-
  existing-name per FR-049) in `src/cua/artifact/store.py`, making T011 pass (depends on T010,
  T011).
- [X] T013 [P] Generate and commit the JSON Schema derived from `CapabilitySpec` in
  `src/cua/artifact/schema_export.py`, writing `artifact/schema/capability.schema.json`
  (depends on T010).
- [X] T014 [P] Define `PolicyDecision` and allowlist config models (permitted destination
  patterns, permitted action types) in `src/cua/policy/models.py`.
- [X] T015 Write the failing policy engine test (allowed action passes, action outside the
  configured allowlist is refused, decision records a reason) in
  `tests/unit/test_policy_engine.py` (depends on T014; MUST fail before T016).
- [X] T016 Implement `authorize()` — the single choke point every action in discovery and
  replay passes through — in `src/cua/policy/engine.py`, making T015 pass (depends on T014,
  T015).
- [X] T017 [P] Write the failing redactor test (credential-shaped values, PII patterns, and
  values bound to a `secret: true` parameter are redacted; non-secret values pass through
  unchanged) in `tests/unit/test_redactor.py` (MUST fail before T018).
- [X] T018 Implement `redact()` — the single function used by logging, artifact writes, and
  evidence writes — in `src/cua/evidence/redact.py`, making T017 pass (depends on T017).
- [X] T019 Configure the structlog JSON Lines processor chain, wired so every log record
  passes through `redact()` before it is emitted, plus human-rendered console output, in
  `src/cua/evidence/logging.py` (depends on T018).
- [X] T020 Implement the per-run evidence writer (structured log, per-step screenshots,
  observation snapshots, `result.json`, all under `evidence/runs/<run_id>/`, all passing
  through `redact()` before write) in `src/cua/evidence/writer.py` (depends on T018, T019).
- [X] T021 [P] Implement `pydantic-settings`-based configuration (`.env` loading, allowlist
  YAML loading into the T014 models) in `src/cua/config/settings.py` (depends on T014).
- [X] T022 Implement the mock legacy servicing console — search, member detail (account
  balances), new-sub-account multi-field form + confirmation screen; frameset/nested-iframe
  structure, table-based layout, inline `onclick` handlers, non-semantic markup, no
  `data-testid` attributes, duplicated non-unique field names; `variant_a` templates — in
  `src/cua/mock_target/app.py` and `src/cua/mock_target/templates/variant_a/`.
- [X] T023 [P] Implement the in-memory seed data fixture (synthetic member IDs/names/balances,
  no real individuals or institutions) in `src/cua/mock_target/data.py`.
- [X] T024 Implement the session-scoped fault-injection toggle (query parameter `?fault=` and
  `cua serve-mock --fault` flag; all six required faults: `no_such_member`,
  `validation_error`, `permission_denied`, `expired_session`, `slow_load`,
  `unexpected_dialog`) in `src/cua/mock_target/faults.py` (depends on T022).
- [X] T025 Implement the Typer + Rich CLI skeleton and the `cua serve-mock` command in
  `src/cua/cli/main.py` (depends on T022, T024).
- [X] T026 Write the import-boundary test walking `replay/`'s transitive import graph,
  failing the build if the `google.genai` package or the `discovery/` package appears in it, in
  `tests/boundary/test_determinism_boundary.py` (Constitution Principle II; passes trivially
  now against the still-empty `replay/`/`discovery/` packages and continues to guard every
  subsequent change).

**Checkpoint**: Foundation ready. The mock console runs (`cua serve-mock`), the artifact
schema round-trips, `authorize()` and `redact()` are the sole choke points, and the
determinism boundary is under continuous test. User story implementation can now begin.

---

## Phase 3: User Story 1 - Discover and Record a Reusable Capability (Priority: P1) 🎯 MVP

**Goal**: An operator gives a natural-language goal + target entry point; the system runs a
genuine LLM-driven discovery loop against the live mock console and produces a versioned,
human-readable draft capability artifact that a reviewer can list, inspect, and approve.

**Independent Test**: Run `cua discover --goal "look up member 12345 and read their current
savings balance" --target-url http://localhost:8000/` with no pre-existing artifact; confirm
it drives the live mock console to completion and writes a draft artifact a person can read
and understand without having watched the run.

Satisfies R1.1, R1.2, R1.3, R1.4, R1.5, R2.1–R2.8, R5.1, N1.

### Implementation for User Story 1

- [X] T027 [US1] Implement the thin google-genai SDK client — one function declaration per
  `Action` kind (click/type/select/navigate/key_press/wait/read), reconstructed and validated
  into the Pydantic `Action` model on our side; `gemini-2.5-pro` default / `gemini-2.5-flash`
  configurable, model IDs read from config — in `src/cua/discovery/llm_client.py` (depends on
  T007; this is the only file permitted to import the `google.genai` package, per Constitution
  Principle II).
- [X] T028 [P] [US1] Write the versioned discovery system prompt (serialized accessibility
  element inventory + goal + history → structured action + reasoning + expected
  postcondition) in `src/cua/discovery/prompts/discovery_v1.md`.
- [X] T029 [US1] Implement the observe→decide→act discovery loop — every action routed
  through `authorize()`, every decision (action, stated reasoning, expected postcondition)
  recorded via the evidence writer, stopping on goal-reached / step-budget / timeout / dead-end
  (no observable screen-state change, or a repeated state, across a bounded number of
  consecutive actions) — in `src/cua/discovery/loop.py` (depends on T008, T016, T020, T027,
  T028).
- [X] T030 [US1] Implement discovery-run → draft-`CapabilitySpec` distillation (decoupled from
  the raw decision transcript; operator-supplied-or-confirmed capability name; new draft
  version under an existing name per FR-049 rather than overwrite) in
  `src/cua/discovery/distill.py` (depends on T012, T029).
- [X] T031 [US1] Add the `cua discover` command (`--goal`, `--target-url`, `--name`,
  `--institution`, `--max-steps`, `--timeout-seconds`, `--model`) to `src/cua/cli/main.py`
  (depends on T030).
- [X] T032 [US1] Add the `cua capabilities list` and `cua capabilities show` commands to
  `src/cua/cli/main.py` (depends on T012).
- [X] T033 [US1] Add the `cua capabilities approve` command — the sole path that moves
  `review_state` from `draft` to `approved` — to `src/cua/cli/main.py` (depends on T012).
- [X] T034 [US1] Add the `cua evidence show` command to `src/cua/cli/main.py` (depends on
  T020).

**Checkpoint**: User Story 1 is independently functional and testable — a real discovery run
against the live mock console produces a reviewable draft artifact.

---

## Phase 4: User Story 2 - Replay a Capability Deterministically (Priority: P1)

**Goal**: Replay a saved capability artifact with typed parameters, with no LLM call anywhere
in the decision loop, returning a structured success/business-outcome/hard-failure result.

**Independent Test**: Using the artifact from User Story 1, run
`cua replay lookup-member-balance --param member_id=12345` with no LLM available at runtime
and confirm it returns the savings balance in the declared output shape.

Satisfies R3.1–R3.8.

### Tests for User Story 2 ⚠️

> Write these tests FIRST, ensure they FAIL before implementation.

- [X] T035 [P] [US2] Write the failing locator resolution ladder test (tries signals in
  robustness order, requires an unambiguous match, records which signal matched, flags a
  lower-priority match as drift rather than failure, treats an ambiguous multi-match as a
  stop-condition) in `tests/unit/test_locator_resolution.py`.
- [X] T036 [P] [US2] Write the failing outcome/recovery classifier test (a state matching a
  known `OutcomeSignature` is reported as a business outcome, not a failure; a state matching
  a `RecoveryPolicy` is retried within its bounded budget then re-classified; an unmatched
  state becomes a hard failure naming step/expected/observed) in
  `tests/unit/test_outcome_classifier.py`.
- [X] T037 [US2] Write the integration test replaying against the local mock application and
  covering every one of the six injected faults, asserting each resolves to exactly one of
  success / business_outcome / hard_failure and never an unclassified exception, in
  `tests/integration/test_replay_faults.py` (requires no network and no model access;
  depends on T024).

### Implementation for User Story 2

- [X] T038 [US2] Implement locator ladder resolution (ranked-signal matching, ambiguity
  detection, drift-warning flagging) in `src/cua/replay/resolver.py`, making T035 pass
  (depends on T007, T035).
- [X] T039 [US2] Implement the deterministic step executor — checkpoint verification before
  proceeding, never assuming an action worked, actions routed through `authorize()`, declared
  outputs returned on success — in `src/cua/replay/executor.py` (depends on T016, T020, T038;
  imports neither `discovery/` nor `google.genai`, per Constitution Principle II).
- [X] T040 [US2] Implement outcome/recovery/hard-failure classification in
  `src/cua/replay/classify.py`, making T036 pass (depends on T036).
- [X] T041 [US2] Wire `replay/executor.py` to `replay/classify.py` so every replay run
  terminates in exactly one of the three `ReplayResult` shapes (depends on T039, T040),
  making T037 pass.
- [X] T042 [US2] Add the `cua replay` command (`<name>`, `--version`, `--institution`,
  `--param`) to `src/cua/cli/main.py` (depends on T041).

**Checkpoint**: User Stories 1 AND 2 both work independently. A capability recorded by US1 can
be replayed deterministically by US2 with zero LLM calls (enforced by T026's boundary test).

---

## Phase 5: User Story 3 - Enforce Safety Guardrails on Every Action (Priority: P2)

**Goal**: Every action in discovery and replay is checked against the allowlist and classified
safe/reversible vs. risky/irreversible; risky actions require human confirmation in discovery
and can only run unattended in replay from an approved artifact where that step was confirmed;
no credential/token/PII value is ever written unredacted.

**Independent Test**: Configure the allowlist to exclude the sub-account submit step, run
discovery toward it, confirm the system refuses and records why; separately inspect any
discovery/replay's logs and artifact and confirm no credential/token/PII value appears.

Satisfies R4.1–R4.4, N2 (behavioral depth beyond Foundational's choke-point wiring).

### Implementation for User Story 3

- [X] T043 [US3] Extend `tests/unit/test_policy_engine.py` with failing risk-classification
  test cases (a control matching risky/irreversible semantics, e.g. a form-submit control on
  the sub-account flow, classifies as `risky_irreversible`; a read/navigate action classifies
  as `safe_reversible`) — MUST fail before T044.
- [X] T044 [US3] Implement the safe/reversible vs. risky/irreversible classifier, driven by
  accessibility-tree control semantics, in `src/cua/policy/risk.py`, making T043 pass.
- [X] T045 [US3] Wire risky/irreversible-action human-confirmation gating into
  `src/cua/discovery/loop.py` — pause and require explicit confirmation the first time a
  risky action is reached (depends on T029, T044).
- [X] T046 [US3] Wire unattended-risky-step refusal into `src/cua/replay/executor.py` — a
  risky step MAY run unattended only if `StepSpec.human_confirmed_when_recorded` is `True`
  AND the artifact's `review_state` is `approved`; otherwise refuse (depends on T039, T044).
- [X] T047 [US3] Wire secret-parameter handling — values bound to an `InputParamSpec` with
  `secret: true` are resolved from the environment at execution time via their symbolic
  reference and never written back into any artifact, log, or evidence file — into
  `src/cua/discovery/distill.py` and `src/cua/replay/executor.py` (depends on T030, T039,
  T018).
- [X] T048 [US3] Ship a realistic default allowlist config (permitted destinations/actions for
  the shipped mock console, sub-account submit excluded unless explicitly allowlisted) in the
  config loaded by `src/cua/config/settings.py` (depends on T021).

**Checkpoint**: Safety guardrails are independently verifiable — a deliberately excluded
action is refused in both discovery and replay, risky steps require confirmation, and no
secret/PII value appears anywhere in evidence.

---

## Phase 6: User Story 4 - Escalate to a Human and Hand Back Control (Priority: P2)

**Goal**: When discovery is stuck or replay hits an unrecoverable condition, the system raises
an intervention request with full context; a human operates the same live session via the
operator console, resolves it, and hands control back; the system re-observes and
re-verifies its checkpoint before resuming, and the handoff is captured as evidence.

**Independent Test**: Trigger the `unexpected_dialog` fault during a replay, confirm an
intervention request is raised with full context, manually resolve it via the operator
console, hand control back, and confirm the run re-verifies its checkpoint and resumes rather
than blindly continuing.

Satisfies R6.1–R6.7.

### Tests for User Story 4 ⚠️

> Write this test FIRST, ensure it FAILS before implementation.

- [X] T049 [P] [US4] Write the failing control-transfer state machine test (exactly one
  holder — `agent` or `human` — at any time; the non-holder is refused when attempting to
  act; a lease acquired by the human blocks agent action until explicitly transferred back)
  in `tests/unit/test_control_state_machine.py`.

### Implementation for User Story 4

- [X] T050 [P] [US4] Define `ControlLease`, `Session`, `InterventionRequest` in
  `src/cua/control/models.py` per `data-model.md`. (`data-model.md` defines no separate
  `Session` entity — `ControlLease.session_id` is the session identifier; none was invented.)
- [X] T051 [US4] Implement acquire/release/transfer lease logic in `src/cua/control/lease.py`,
  making T049 pass (depends on T050, T049).
- [X] T052 [US4] Wire `src/cua/surface/playwright_adapter.py` to check `ControlLease.holder`
  before every `act()` call and refuse when the caller does not hold the lease (depends on
  T008, T051).
- [X] T053 [US4] Wire `src/cua/discovery/loop.py`'s dead-end detection to raise an
  `InterventionRequest` (instead of merely stopping) carrying capability/goal, current step,
  current observation + screenshot, and reason (depends on T029, T050).
- [X] T054 [US4] Wire `src/cua/replay/executor.py`'s unrecoverable-condition detection (no
  matching outcome or recovery policy) to raise an `InterventionRequest` the same way (depends
  on T039, T050).
- [X] T055 [US4] Wire re-observe-and-re-verify-checkpoint-before-resuming into both
  `src/cua/discovery/loop.py` and `src/cua/replay/executor.py` when control returns from a
  lease transfer (depends on T053, T054, T051).
- [X] T056 [US4] Wire before/after observation comparison and the human's note into
  `src/cua/control/lease.py` and the evidence writer on hand-back (depends on T051, T020).
- [X] T057 [US4] Implement the operator console FastAPI app — `GET /interventions`,
  `GET /interventions/{run_id}`, `POST /interventions/{run_id}/resume`,
  `POST /interventions/{run_id}/abort`, `POST /interventions/{run_id}/fail`,
  `GET`/`POST /capabilities/{name}/versions/{version}/approve` — in
  `src/cua/console/app.py`, per `contracts/operator-console.md` (depends on T051, T012).
- [X] T058 [P] [US4] Implement the Jinja2 templates for the intervention list/detail pages and
  the approval confirmation page in `src/cua/console/templates/` (HTMX-from-CDN polling for
  the intervention list; no separate JS build step).
- [X] T059 [US4] Add the `cua serve-console` command to `src/cua/cli/main.py` (depends on
  T057).

**Checkpoint**: All four P1/P2 user stories are independently functional. A stuck run
genuinely hands off to a human via the operator console and resumes correctly.

---

## Phase 7: User Story 5 - Reuse a Capability Across a Second Institution (Priority: P3)

**Goal**: A capability recorded against the first mock console variant replays successfully
against the second, differently-branded variant using a small override layer, with no change
to the originally recorded flow.

**Independent Test**: Take the artifact from User Story 1/2, apply an override for the second
console variant, replay it, and confirm success with correctly typed outputs and no change to
the original recorded flow.

Satisfies R7.2.

### Implementation for User Story 5

- [X] T060 [P] [US5] Define `InstitutionOverride` and the target/outcome override merge model
  in `src/cua/artifact/override.py` per `data-model.md`.
- [X] T061 [US5] Implement override-file loading and merge-over-base-artifact logic (patches
  `steps[*].action_template.target.signals` and `known_outcomes[*].detection` only; step
  order, parameters, outputs, and success condition are untouched) in
  `src/cua/artifact/override.py` (depends on T060, T012).
- [X] T062 [US5] Wire `--institution` on `ReplayRequest` to resolve and apply the matching
  `InstitutionOverride` before execution in `src/cua/replay/executor.py` (depends on T039,
  T061).
- [X] T063 [P] [US5] Implement the second institution's Jinja2 templates (different branding,
  labels, and slightly different layout, same routes) in
  `src/cua/mock_target/templates/variant_b/`.

**Checkpoint**: All five user stories are independently functional. The capability recorded in
US1 replays against both console variants — natively against `variant_a`, via override against
`variant_b`.

---

## Phase 8: Polish & Cross-Cutting Concerns

**Purpose**: Deliverables required by the brief (D1–D8) that sit outside any single user
story, plus final traceability bookkeeping.

- [X] T064 [P] Write `/README.md`: setup, configuration (including `GEMINI_API_KEY`), how
  to run the system (or as much of it as possible) without any live external service, and the
  demo path with the exact commands from `quickstart.md` steps 1–4. Satisfies D1, D2.
- [X] T065 [P] Write `/REPORT.md` (approximately one to three pages) using exactly these seven
  headings, in this order, verbatim: Architecture; Artifact schema; Determinism & error
  handling; Heterogeneity & multi-tenant; Escalation & handoff; Safety; Cuts. Record every
  deliberate mock/stub/simplification here with its reason, per Constitution Principle X and
  FR-053. Satisfies D3.
- [X] T066 Run a genuine end-to-end discovery goal against the live mock console (per
  `quickstart.md` step 2) and commit its full evidence (structured log, screenshots,
  observation snapshots) under `/evidence/`. Satisfies N1, D5. Evidence:
  `evidence/runs/discover-5545f083/`. Two real bugs were found and fixed by this run (missing
  entry-point step in `distill.py`; an escalation-bypassing code path in
  `replay/executor.py`) — see `/REPORT.md` Determinism & error handling.
- [X] T067 [P] Commit the resulting example capability artifact YAML under `/evidence/`.
  Satisfies D4. `evidence/example-artifact/lookup-member-balance-v1.yaml`.
- [X] T068 Run and commit evidence for a successful deterministic replay of that artifact
  (per `quickstart.md` step 4) under `/evidence/`. Satisfies D6. Evidence:
  `evidence/runs/replay-c5dfe66a/` (`GEMINI_API_KEY` unset, exit 0).
- [X] T069 Run and commit evidence for a replay that hits an exceptional state (per
  `quickstart.md` step 5, e.g. `unexpected_dialog` or `validation_error`) under `/evidence/`,
  showing how the system detects and reports it. Satisfies D7. Evidence:
  `evidence/runs/replay-e9c02bee/` — a real `no_such_member`-faulted session, correctly
  escalated to a real, separately-running operator console and resolved there.
- [ ] T070 Confirm the repository is hosted publicly before submission. Satisfies D8 — the one
  ID `plan.md`'s Traceability Gate reports as having no code-level component; this task is
  its only coverage. **Not completed**: `origin` (github.com/Rikhila0717/interfaceAI) is now
  configured, but `main` has never been pushed there, so the repo isn't actually hosted yet.
  Pushing is an action for the repository owner, not something taken unilaterally — see
  `/REPORT.md` Cuts.
- [X] T071 Update every row's Status column and "Where satisfied" evidence in
  `docs/requirements-traceability.md` to reflect what actually landed, citing the file/module
  or evidence path for each (Constitution Principle XI — a row is not done without evidence).
  Every row is ☑ except D8 (blocked on T070).
- [X] T072 Run `quickstart.md` end to end (all 8 steps) as final validation; run `mypy --strict`,
  `ruff check`, and the full `pytest` suite and confirm all pass in CI. Steps 1–5 and 8
  live-verified this phase (two real inconsistencies found and fixed: `variant-a`/`variant-b`
  hyphenation vs. the actual `variant_a`/`variant_b` convention, and step 6's
  `unexpected_dialog` trigger not applying to `lookup-member-balance`'s flow — corrected to
  `no_such_member`, the fault actually exercised in `evidence/runs/replay-e9c02bee/`); steps
  6–7 live-verified in Phases 6–7 and spot-checked again this phase after `distill.py`'s and
  `config/allowlist.yaml`'s Phase 8 fixes. `mypy --strict`/`ruff check`/`pytest` (85/85) all
  pass locally; "confirm in CI" is not verifiable without D8's hosted repo actually triggering
  `.github/workflows/ci.yml`.

---

## LLM Provider Fallback (Beyond Assignment Scope — Do Not Start Before Phase 8 Is Complete)

Operational resilience addition made after hitting a real Gemini free-tier 503/429 during manual
testing (see `research.md` "LLM provider fallback"). Maps to no requirement ID in
`docs/requirements-traceability.md` — record it explicitly as a beyond-assignment-scope
addition in `/REPORT.md`'s Cuts section once built, the same way the Stretch Goal capability
catalog is handled, never folded into the traceability table as if required. Task IDs continue
from T075 (after T073–T074, reserved by the Stretch Goal below) to avoid renumbering any
existing task; this phase is sequenced before the Stretch Goal in the plan's priority order
even though its task IDs are numerically higher.

- [X] T075 [P] Extract the shared `_resolve_target()`/`_current_value()` element-ref-resolution
  helpers currently living in `discovery/llm_client.py` into a new
  `discovery/target_resolution.py` module; update `discovery/llm_client.py` to import from it.
  Both `GroqLLMClient` (T076) and the existing Gemini client depend on this module — no
  behavior change for the existing Gemini path. Done: `discovery/target_resolution.py`
  (`resolve_target`/`current_value`), imported by `llm_client.py`.
- [X] T076 Implement `discovery/groq_client.py` (`GroqLLMClient`, implements the `DiscoveryLLM`
  Protocol from `discovery/llm_client.py`): a single `perform_action` tool declared with a real
  `oneOf`-based JSON Schema over the `Action` discriminated union (per the plan's decision to
  use Groq/OpenAI-compatible native `oneOf` support instead of Gemini's
  one-function-per-Action-kind workaround), using `openai/gpt-oss-120b`
  as the default model, importing `_resolve_target()`/`_current_value()` from
  `discovery/target_resolution.py` (T075). Done: `discovery/groq_client.py` +
  `discovery/prompts/discovery_groq_v1.md`; `groq>=1.6.0` added to `pyproject.toml`.
- [X] T077 Implement `discovery/fallback_client.py` (`FallbackLLMClient`, implements the
  `DiscoveryLLM` Protocol): wraps a primary (Gemini) and secondary (`GroqLLMClient`, T076)
  client with STICKY per-run fallback — once the primary raises once in a run, stay on the
  secondary for the rest of that run. Catches only `google.genai.errors.ServerError` and
  `google.genai.errors.ClientError`, never a bare `except Exception`. Populates the new
  `provider`/`model` fields on `DiscoveryDecision` (see `data-model.md`) so evidence shows
  which provider produced each decision. Done: `discovery/fallback_client.py`; `provider`/
  `model` added to `ActionDecision`/`FinishDecision` (`llm_client.py`) and `DiscoveryDecision`
  (`loop.py`), copied through on every decision and into the `decision`/`goal_declared_finished`
  log events.
- [X] T078 [P] Unit test `tests/unit/test_fallback_client.py` for `FallbackLLMClient`'s fallback
  logic using two fake `DiscoveryLLM` clients (one that always raises
  `google.genai.errors.ServerError`, one that always succeeds) — no network access required;
  asserts the sticky behavior (stays on the fake secondary for the remainder of the run after
  one failure) and that `provider`/`model` are set correctly on the returned `DiscoveryDecision`.
  Done: 5 tests, all passing (fallback trigger, stickiness, primary-only path, `FinishDecision`
  provider/model propagation, non-provider exceptions never swallowed).
- [X] T079 [P] Add `groq_api_key: str | None` (env var `GROQ_API_KEY`) to `config/settings.py`;
  absence must mean "no fallback configured" — `cua discover` still works Gemini-only, never a
  crash. Add `GROQ_API_KEY=` to `.env.example` with a comment noting it's optional. Done.
- [X] T080 Wire `cli/main.py::discover()` to construct a `FallbackLLMClient` (T077) wrapping the
  existing Gemini client only when `GROQ_API_KEY` is set (T079), else behave exactly as today.
  Add the `--fallback-model` CLI flag (default `openai/gpt-oss-120b`),
  symmetric with the existing `--model` flag, per `contracts/cli.md`. Done.
- [X] T081 Update `tests/boundary/test_determinism_boundary.py`'s forbidden-import check from a
  single hardcoded `google.genai` name to a list of forbidden provider-SDK module prefixes
  (including the Groq/OpenAI-compatible client import used by `discovery/groq_client.py`),
  matching Constitution v1.2.0 Principle II's generalized wording. Done: `FORBIDDEN_PREFIXES`
  now also includes `groq`; scanner self-test extended with `groq`/`groq.types.chat` cases.
- [X] T082 Add a `/REPORT.md` Cuts-section entry recording the Groq fallback as a deliberate,
  beyond-assignment-scope addition (maps to no requirement ID), citing `discovery/groq_client.py`,
  `discovery/fallback_client.py`, and the sticky-fallback trigger condition (Gemini's own
  internal retry exhausted, not a normal action failure). Done: `/REPORT.md` Cuts section.

`mypy --strict`, `ruff check`, and the full `pytest` suite (90/90) all pass locally after this
phase. Live-tested end to end against the real Groq API: `GEMINI_API_KEY` intentionally
invalidated → real Gemini `ClientError` (400) → `FallbackLLMClient` switched to Groq → three
real, correctly-reasoned decisions (`type`, `click`, `read`) via `openai/gpt-oss-120b` —
evidence at `evidence/runs/discover-d702e013/`. This test also forced a fallback-model
correction: the originally-pinned `meta-llama/llama-4-scout-17b-16e-instruct` has been fully
removed from Groq's catalog (a real 404), and no currently-available Groq model accepts an
image input at all (confirmed via a direct probe) — `DEFAULT_MODEL` is now `openai/gpt-oss-
120b` and the Groq path sends text-only content, dropping the screenshot (supporting context
per FR-004; the accessibility-tree inventory is unaffected). See research.md's dated entry for
the full account. That same run also surfaced an unrelated, pre-existing bug — a long-idle
(~37 min) headed browser became unreachable when a `dead_end` intervention was resumed,
crashing the process with an uncaught `TargetClosedError`. Unrelated to this phase, but fixed
while here: a new `SurfaceUnavailableError` (`surface/protocol.py`) is now part of
`SurfaceAdapter.observe()`'s contract, caught cleanly at every `observe()`/`act()` call site
in `discovery/loop.py` as a new `surface_unavailable` `StopReason` — see `/REPORT.md`
Determinism & error handling, `docs/requirements-traceability.md` R1.3/R6.4, and
`tests/unit/test_discovery_surface_unavailable.py`.

### LLM Provider Fallback: cost & reliability hardening (T083-T087)

A manual-testing run of this feature (Scenario 1, `manual-tests.md`) exhausted a real Groq
free-tier rate limit and crashed with an uncaught `groq.RateLimitError`. Still beyond
assignment scope, maps to no requirement ID — see research.md's 2026-08-24 dated entry for
the full design, including alternatives investigated and explicitly declined (server-side
conversation state, a retry queue, a smaller default model).

- [X] T083 [P] Bound `history_summary` (`discovery/loop.py`, `HISTORY_WINDOW = 15`) — computed
  fresh each call from the last N decisions instead of accumulated unboundedly, with an
  omission marker when truncated. Done: `_bounded_history_summary()`; `tests/unit/
  test_discovery_history_bounding.py`.
- [X] T084 [P] Extract and lossless-trim `serialize_inventory()` into
  `discovery/target_resolution.py` (previously duplicated verbatim in `llm_client.py` and
  `groq_client.py`) — omits empty/default JSON keys, skips genuinely unreferenceable elements,
  keeps `ref` numbering aligned to each element's original index. Done: `tests/unit/
  test_target_resolution.py`.
- [X] T085 Restructure `GroqLLMClient`'s request into real multi-turn `messages` (system,
  stable `"Goal: ..."`, one message per bounded history line, always-fresh inventory last)
  instead of one flattened string, so Groq's automatic prefix-based prompt caching can apply.
  Live-verified against the real Groq API post-change. Done: `tests/unit/test_groq_client.py`.
- [X] T086 [P] Raise `GroqLLMClient`'s `max_retries` to 5 (default 2). Done.
- [X] T087 Add `LLMUnavailableError` (`discovery/llm_client.py`) and a new `llm_unavailable`
  `StopReason`, raised by `GroqLLMClient` when `groq.APIError` survives every retry, caught at
  `loop.py`'s `decide()` call site. Deliberately not raised by `LLMClient` (Gemini) —
  `FallbackLLMClient` needs the raw `ServerError`/`ClientError` to decide whether to fall back
  at all. Done: `docs/requirements-traceability.md` R1.3; `tests/unit/
  test_discovery_history_bounding.py`, `tests/unit/test_groq_client.py`.

`mypy --strict`, `ruff check`, and the full `pytest` suite (104/104) all pass locally after
this phase.

### Two real bugs found by the first live run under the hardening above (T088-T089)

Manually running the `manual-tests.md` Scenario 1 goal surfaced two genuine bugs, both traced
against real evidence (observation snapshots, run timestamps), not guessed, and both fixed.

- [X] T088 [P] Fix `target_resolution.py::_is_worth_showing()` — the "lossless" inventory
  filter from T084 was silently hiding every empty, not-yet-filled-in form field (same shape
  as a genuinely blank decorative element), causing two live runs in a row to reference an
  adjacent label instead of the real, now-invisible textbox. Interactive roles (`textbox`,
  `searchbox`, `checkbox`, `radio`, `combobox`, `button`, `link`) are now always shown
  regardless of content; only structural/decorative roles are skipped when blank. Done:
  `tests/unit/test_target_resolution.py::test_blank_interactive_elements_are_never_skipped`;
  live-verified — a retried discovery run correctly typed into the real `memberId`/deposit/
  nickname fields afterward.
- [X] T089 Fix `loop.py`'s `timeout_seconds` counting time spent waiting for a human to
  resolve an intervention — a run whose real work took ~30s timed out immediately after a
  human took 4m49s to resolve a `dead_end` escalation. Added a `paused_seconds` accumulator
  excluding `wait_for_resolution()` time from the elapsed-time check. Provider-agnostic, same
  treatment as `surface_unavailable`/`llm_unavailable`. Done:
  `docs/requirements-traceability.md` R1.3/R6.4; `tests/unit/
  test_discovery_timeout_pauses_for_intervention.py`.

`mypy --strict`, `ruff check`, and the full `pytest` suite (106/106) all pass locally after
this block.

---

## Stretch Goal (Optional — Do Not Start Before Phase 8 Is Complete)

Per the plan input: "Stretch goal, only after the full core thread works end to end... Do not
begin any other stretch goal." Maps to no requirement ID in `docs/requirements-traceability.md`
(see `contracts/capability-catalog.md`) — if built, record it explicitly as a stretch addition
in `/REPORT.md`'s Cuts section, not folded into the traceability table as if required.

- [ ] T073 [P] Implement `GET /catalog/capabilities` and
  `POST /catalog/capabilities/{name}/invoke` (thin wrapper over the existing
  `replay/executor.py`, no new execution path) per `contracts/capability-catalog.md`.
- [ ] T074 Record one invocation via this endpoint under `/evidence/`, demonstrating the same
  `ReplayResult` shape as the CLI path.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — start immediately.
- **Foundational (Phase 2)**: Depends on Setup — BLOCKS all user stories.
- **User Story 1 (Phase 3)**: Depends on Foundational only.
- **User Story 2 (Phase 4)**: Depends on Foundational; consumes artifacts User Story 1
  produces, but its own tasks (resolver/executor/classify) are independent of US1's discovery
  code — can be built in parallel with US1 by a second developer once Foundational is done, as
  long as a hand-authored or fixture artifact stands in for US1's output during development.
- **User Story 3 (Phase 5)**: Depends on Foundational + US1 (discovery loop) + US2 (replay
  executor) existing, since it wires additional behavior into both.
- **User Story 4 (Phase 6)**: Depends on Foundational + US1 + US2 (wires escalation into both
  loop.py and executor.py).
- **User Story 5 (Phase 7)**: Depends on Foundational + US2 (wires into replay/executor.py).
- **Polish (Phase 8)**: Depends on all five user stories being complete.
- **LLM Provider Fallback (Optional, beyond assignment scope)**: Depends on Phase 8 being
  complete in full (needs the finished `discovery/llm_client.py` `DiscoveryLLM` Protocol and
  `DiscoveryDecision` model to build against). Independent of the Stretch Goal below — either
  can be done first, or in parallel by separate developers.
- **Stretch (Optional)**: Depends on Phase 8 being complete in full.

### Within Each Phase

- Tests (where included, per Constitution VII/II) are written and confirmed to FAIL before
  the implementation task that makes them pass.
- Models before stores/engines that persist or evaluate them.
- Foundational choke points (`authorize()`, `redact()`) before anything that must route
  through them.
- Story complete (checkpoint) before moving to the next priority, if working sequentially.

### Parallel Opportunities

- All Setup tasks marked [P] can run in parallel.
- Within Foundational: T007/T009/T013/T014/T017/T021/T023 are each parallelizable against
  unrelated files; T008, T011→T012, T015→T016, T018→T019→T020, T024→T025 are sequential
  chains.
- Once Foundational is done, User Story 1 and User Story 2 can be staffed in parallel (see
  note above); User Stories 3, 4, and 5 each require US1+US2 (and, for US3/US4, both) to exist
  first, so they are not parallelizable against 1/2, but US3, US4, and US5 have no direct
  dependency on each other's *tasks* (only on the shared US1/US2 code they modify) and could
  be staffed in parallel by separate developers coordinating around shared files
  (`loop.py`, `executor.py`).

---

## Parallel Example: Foundational Phase

```bash
# Independent model/config files — launch together:
Task: "Define SurfaceAdapter Protocol, Observation, ObservedElement... in src/cua/surface/protocol.py"
Task: "Define CapabilitySpec, StepSpec, Checkpoint... in src/cua/artifact/models.py"
Task: "Define PolicyDecision and allowlist config models in src/cua/policy/models.py"
Task: "Implement in-memory seed data fixture in src/cua/mock_target/data.py"
```

## Parallel Example: User Story 2

```bash
# Both failing tests, different files — launch together:
Task: "Write failing locator resolution ladder test in tests/unit/test_locator_resolution.py"
Task: "Write failing outcome/recovery classifier test in tests/unit/test_outcome_classifier.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 + User Story 2 Only)

1. Complete Phase 1: Setup.
2. Complete Phase 2: Foundational (blocks everything).
3. Complete Phase 3: User Story 1 — a real discovery run producing a reviewable artifact.
4. Complete Phase 4: User Story 2 — that artifact replays deterministically.
5. **STOP and VALIDATE**: `quickstart.md` steps 1–4 end to end. This is the smallest slice
   that demonstrates the brief's through-line ("the model discovers, the artifact becomes a
   reusable capability, deterministic replay is how it's invoked") and is the suggested MVP
   scope — User Story 1 alone produces nothing replayable, so the MVP here is US1+US2 together,
   not US1 in isolation.

### Incremental Delivery

1. Setup + Foundational → mock console runs, choke points exist, boundary test guards.
2. Add US1 → discovery produces a real artifact → demo-able.
3. Add US2 → that artifact replays with zero LLM calls → MVP complete.
4. Add US3 → guardrails independently verifiable (allowlist refusal, redaction).
5. Add US4 → escalation/handoff independently verifiable.
6. Add US5 → cross-institution reuse independently verifiable.
7. Phase 8 → deliverables (README, REPORT, evidence, traceability) committed.

---

## Notes

- [P] tasks = different files, no dependencies on incomplete tasks.
- [Story] label maps each task to its user story for traceability; Setup, Foundational, and
  Polish tasks carry no story label by design.
- Every task above also carries an implicit requirement-ID trace via `plan.md`'s Traceability
  Gate table — consult that table (or the phase-level "Satisfies R#.#/N#/D#" lines above) when
  updating `docs/requirements-traceability.md` in T071.
- Commit after each task or logical group.
- Stop at any checkpoint to validate a story independently before continuing.
- Avoid: vague tasks, same-file conflicts marked [P], cross-story dependencies that break a
  story's independent testability beyond what's noted above.