# Feature Specification: Agent Harness Upgrade

**Feature Branch**: `002-agent-harness-upgrade`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: "Extend the Computer-Use Automation System with a post-assignment 'agent harness' upgrade. Today an LLM discovers how to complete a back-office goal by driving a live UI, the successful run is distilled into a versioned workflow artifact, and that artifact is replayed deterministically with no model in the decision loop. All existing behavior, requirements and tests must keep working unchanged..."

**Scope note**: Every requirement in this document maps to no existing `R*`/`N*`/`D*` row in
`docs/requirements-traceability.md` — this entire feature is a declared extension beyond the
original assignment brief. Each requirement is tagged with its own extension ID (`EXT-1`
through `EXT-8`) instead of a brief requirement ID. Nothing in this spec may weaken, soften,
or reinterpret any existing `R*`/`N*`/`D*` requirement or its passing test; all existing
behavior, contracts, and tests from `specs/001-computer-use-automation` must continue to pass
unchanged. Each extension ID must also be recorded in the design write-up (`/REPORT.md` and/or
the planning phase's `plan.md`) as a declared, out-of-brief extension.

## Clarifications

### Session 2026-12-02

- Q: For the assistant-facing connection (EXT-1), what trust/authentication boundary should
  apply when Claude Desktop or Claude Code connects to run approved workflows? → A: Same
  boundary as the local CLI — no separate login, token, or API key; whoever can invoke the
  system locally can connect an assistant to it.
- Q: FR-017 requires hooks to run in a "defined, predictable order." How should that ordering
  be determined when a new hook is added alongside the three built-in ones (safety check,
  redaction, audit log)? → A: Explicit numeric priority declared at registration; hooks run in
  ascending priority order, with the three built-ins given fixed default priorities.
- Q: FR-026 counts "wasted steps" in the trajectory report as steps that repeat a prior action
  or make no new progress. What should count as a wasted step? → A: Observation-diff based — a
  step is wasted if it repeats the immediately preceding action+target, or if the observation
  after the action is unchanged from the observation before it.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - An AI assistant replays an approved workflow (Priority: P1) [EXT-1]

An operator who already uses Claude Desktop or Claude Code wants their assistant to run an
approved back-office workflow on their behalf — list what's available, kick one off with
inputs, and later pull up the report of a run that already happened — without the assistant
ever being able to discover new flows, approve drafts, touch the allowlist, or see a secret
value.

**Why this priority**: This is the headline capability of the upgrade — everything else in
this spec exists to make this safe. Without it, nothing in the feature description is
delivered.

**Independent Test**: Can be fully tested by connecting an MCP-capable assistant client,
listing workflows, running one named approved workflow with non-secret inputs, confirming the
result matches one of the three CLI result shapes, and fetching a prior run's report by ID —
all without starting a discovery run or touching the allowlist.

**Acceptance Scenarios**:

1. **Given** at least one approved workflow and one draft workflow exist, **When** the
   assistant asks for the list of available workflows, **Then** it receives the approved
   workflow's name, description, and typed inputs (including which are secret), and the draft
   workflow does not appear anywhere in the response.
2. **Given** an approved workflow with a non-secret required input, **When** the assistant
   runs it by name with a value for that input, **Then** the assistant receives exactly one of:
   success with declared outputs, an expected business outcome, or a hard failure — the same
   three shapes the command line produces for the same workflow and input.
3. **Given** an approved workflow that has a secret input, **When** the assistant attempts to
   run it while supplying a value for that secret input, **Then** the request is refused before
   any browser action occurs, and the refusal does not echo the supplied value back.
4. **Given** a run that is blocked waiting on a human operator, **When** the assistant fetches
   that run's status or report, **Then** it receives a clear "needs a human" response that
   identifies the run and points to the operator console, and the assistant process does not
   hang or crash.
5. **Given** a run is already in progress using the shared browser session, **When** a second
   run request (from the assistant or the command line) arrives, **Then** the second request
   receives a clear "busy" response rather than queuing silently, blocking, or corrupting the
   in-progress run.
6. **Given** a completed run ID, **When** the assistant fetches its report at any later time,
   **Then** it receives the same report content a local operator would see via the existing
   report-lookup path, with secrets still absent.
7. **Given** a workflow that is outside the configured allowlist for some step, **When** the
   assistant attempts to run it, **Then** the run is refused with the same allowlist
   enforcement that a local CLI-initiated run would receive — no separate, weaker check exists
   for assistant-initiated runs.

---

### User Story 2 - Hooks guard every action in a predictable, extensible way (Priority: P1) [EXT-5a]

A maintainer wants to add a new cross-cutting check (or verify an existing one) around every
action the system takes — in discovery and in replay — without touching the main decision loop,
and wants certainty that the existing safety check, redaction, and audit log still run exactly
once each, in a known order, whether or not any new hook is present.

**Why this priority**: This is the structural foundation every other P1/P2 item in this spec
relies on (redaction-before-model, resumable discovery, and reliable measurement all depend on
hook points firing reliably and in order). It is grouped with Item 5 at P1 per the brief.

**Independent Test**: Can be fully tested by registering a deliberately failing hook, running
one action in both discovery and replay, and confirming the action was blocked before taking
effect; separately, by registering a benign new hook and confirming the three existing
concerns (safety check, redaction, audit log) still each run exactly once, in the same relative
order as before the new hook was added, with no change to the discovery loop or replay executor
source.

**Acceptance Scenarios**:

1. **Given** the existing safety check, redaction, and audit-log concerns, **When** any action
   runs during discovery or replay, **Then** each of the three concerns runs exactly once,
   before and/or after the action as appropriate, in a fixed and documented order.
2. **Given** a newly registered hook that raises an error when it runs, **When** an action it
   wraps is attempted, **Then** the action is blocked and does not take effect, and the failure
   is recorded like any other blocked action.
3. **Given** a newly registered hook that does nothing but observe, **When** it is added,
   **Then** no existing hook's behavior, order, or the main discovery/replay loop's source
   changes to accommodate it.
4. **Given** the safety check and the redactor each already have exactly one implementation in
   the system, **When** they are wired in as hooks, **Then** no second implementation of either
   concern is introduced.

---

### User Story 3 - A killed discovery run resumes without repeating work (Priority: P1) [EXT-5b]

An operator's discovery run is interrupted — the process crashes, is killed, or is deliberately
paused — partway through driving the UI toward a goal. The operator wants to resume it later
and have it pick up from the last completed step, not restart from scratch and not blindly
replay actions against a UI that may have changed underneath it.

**Why this priority**: Discovery runs against a live UI can be long-running and expensive
(human time, model time); losing all progress on any interruption makes the discovery workflow
unreliable in practice. Grouped with Item 5 at P1 per the brief.

**Independent Test**: Can be fully tested by starting a discovery run, forcibly killing the
process after at least one step completes, then resuming it and confirming it finishes the goal
without re-executing any already-completed step, with no secret present in the saved resume
state.

**Acceptance Scenarios**:

1. **Given** a discovery run that has completed at least one step, **When** the process is
   killed, interrupted, or explicitly paused, **Then** its progress, recent history, remaining
   step and time budgets, and any pending human-approval state are preserved on disk.
2. **Given** a preserved discovery run, **When** it is resumed, **Then** no already-completed
   step is re-executed, and the run continues using its remaining step and time budgets rather
   than resetting them.
3. **Given** a preserved discovery run whose saved state would require a secret value, **When**
   that state is inspected, **Then** no secret value is present in it.
4. **Given** a resumed discovery run, **When** the live UI's state cannot be confirmed to match
   the state the run left off at, **Then** the system raises a request for a human decision
   instead of proceeding with the next planned action.
5. **Given** a resumed discovery run whose live UI state is confirmed to match, **When** it
   continues, **Then** it proceeds normally toward the goal using the preserved progress.

---

### User Story 4 - Trajectory evaluation scores discovery by its path, not just its ending (Priority: P1) [EXT-5c]

A maintainer wants to know whether a change to the discovery loop (such as adding hooks or
resumability) made discovery runs more or less efficient at reaching the same goal — not just
whether they eventually succeeded, but how directly they got there.

**Why this priority**: The brief requires an honest, measured before/after claim about the hook
and checkpoint changes, in whichever direction the numbers actually go. That claim is only
possible if a baseline is captured before this feature's other P1 changes land. Grouped with
Item 5 at P1 per the brief.

**Independent Test**: Can be fully tested by running discovery for the same goal 10+ times
before this feature's hook/checkpoint changes land (the baseline) and 10+ times after, and
producing a report for each with steps-to-goal median/spread, stop-reason distribution,
goal-reached rate, and wasted-step count, without any claim about improvement or regression that
isn't backed by those two measured reports.

**Acceptance Scenarios**:

1. **Given** a goal and a target, **When** the trajectory evaluation command runs discovery for
   that goal N times (N ≥ 10), **Then** it reports the median and spread of steps-to-goal across
   the completed runs.
2. **Given** the same N runs, **When** the report is produced, **Then** it includes the
   distribution of stop reasons across all runs and the fraction of runs that reached the goal.
3. **Given** the same N runs, **When** the report is produced, **Then** it includes a count,
   per run and in aggregate, of wasted steps — steps that repeat the immediately preceding
   action and target, or whose post-action observation is unchanged from the pre-action
   observation.
4. **Given** a baseline report captured before the P1 hook/checkpoint/resumability changes and a
   second report captured after, **When** a before/after claim is made, **Then** the claim cites
   both measured reports and states the direction honestly, even if it shows a regression.
5. **Given** the trajectory evaluation command, **When** it runs, **Then** it drives a real
   discovery loop (the same one used elsewhere in the system) rather than a simulated stand-in.

---

### User Story 5 - Sensitive page content is scrubbed before it reaches the model (Priority: P2) [EXT-2]

An operator running discovery against a UI that displays sensitive data (account numbers,
balances, names) wants the model driving discovery to never see the raw sensitive values — only
the structural information it needs to decide what to click or type — while the agent still
reaches the goal.

**Why this priority**: This closes a real data-exposure gap in the existing system (today,
redaction protects what's written to disk but not what's sent to the model) without requiring
the assistant-facing or reusable-workflow work to land first.

**Independent Test**: Can be fully tested by running discovery against a page containing known
sensitive values, inspecting exactly what was sent to the model for that step, confirming the
sensitive values were replaced using the same redaction rule set used for logs and artifacts,
and confirming the run still reaches its goal and its summary reports a redaction count greater
than zero.

**Acceptance Scenarios**:

1. **Given** a page observation containing one or more sensitive values, **When** that
   observation is sent to the model, **Then** every sensitive value is scrubbed using the same
   rule set already applied to logs and artifacts — not a second, separate rule set.
2. **Given** a scrubbed observation, **When** the model proposes its next action from it,
   **Then** the agent can still complete the goal (the scrubbing preserves enough structure —
   labels, roles, layout — to act on).
3. **Given** any completed or stopped discovery or replay run, **When** its run summary is
   produced, **Then** the summary states how many fields were redacted during that run.

---

### User Story 6 - A discovered workflow is saved with inputs instead of baked-in values (Priority: P2) [EXT-3]

An operator who just finished a discovery run — say, one that looked up one specific member's
balance — wants to save that flow once and then run it again for any member, without the
specific member ID (or any other typed value) being frozen into the artifact.

**Why this priority**: Without this, every discovery run produces a workflow usable for exactly
one set of literal values, which defeats the purpose of having a reusable artifact at all. It
is independent of the assistant and reliability work.

**Independent Test**: Can be fully tested by running one discovery, saving it while marking one
typed value as a named, typed input (and, separately, one as a named secret input), then
replaying the saved workflow twice with two different non-secret input values and confirming
both replays succeed with the expected different results, and confirming the secret input value
was never written to disk or passed on a command line.

**Acceptance Scenarios**:

1. **Given** a completed discovery run with one or more values typed during the run, **When**
   the operator saves it as a workflow, **Then** they can designate any of those typed values as
   a named input with a type, and flag any of them as secret.
2. **Given** a saved workflow with a non-secret named input, **When** it is replayed twice with
   two different values for that input, **Then** both replays use the supplied value rather than
   the literal value typed during discovery.
3. **Given** a saved workflow with a secret named input, **When** it is replayed, **Then** the
   secret's value is read from the environment, never typed on the command line and never
   written to disk in the artifact or in evidence.

---

### User Story 7 - Reliability is measured across UI variations, without a model (Priority: P2) [EXT-4]

A maintainer wants one command that replays a chosen set of approved workflows against many
different versions of the target UI (relabeled controls, reordered fields, injected faults,
slow loads), repeated enough times to get a stable signal, and reports a success rate that is
honest about exactly which variations were actually tried.

**Why this priority**: This gives a repeatable, model-free reliability signal the team can use
to catch regressions in locator/checkpoint robustness, independent of the assistant and
parameterization work.

**Independent Test**: Can be fully tested by running the command against at least two approved
workflows and at least two UI variations, repeated at least twice each, and confirming the
report breaks success down overall, per workflow, and per variation; separates expected business
outcomes from hard failures; lists every variation actually exercised; and can be made to fail
by setting the success-rate threshold above what was measured.

**Acceptance Scenarios**:

1. **Given** a chosen set of approved workflows and a chosen set of UI variations, **When** the
   reliability command runs, **Then** each workflow is replayed against each selected variation,
   repeated a configured number of times, with no model call made at any point.
2. **Given** the completed runs, **When** the report is produced, **Then** it states the success
   rate overall, broken down per workflow, and broken down per variation, with expected business
   outcomes counted separately from hard failures.
3. **Given** a configured success-rate threshold, **When** the measured overall rate falls below
   it, **Then** the command reports failure.
4. **Given** the completed report, **When** it is read, **Then** it explicitly lists which
   variations were tried, so the reported number cannot be mistaken for a broader claim than
   what was actually exercised.

---

### User Story 8 - Step-level traces can be exported for external tracing tools (Priority: P3) [EXT-6]

A maintainer who already uses an external tracing tool (such as Langfuse) wants to optionally
export this system's step-level traces — including per-model-call cost and latency — to that
tool, without changing what the local evidence log records or exposing anything the redactor
would otherwise strip.

**Why this priority**: Lowest priority, explicitly optional — useful for teams with existing
observability tooling, but not required for the system's core guarantees.

**Independent Test**: Can be fully tested by enabling the export setting (off by default),
running one discovery run with at least one model call, confirming traces including per-call
cost and latency are exported in a widely supported trace format, confirming the local evidence
log is unchanged and remains authoritative, and confirming a sensitive value present in a step
does not appear in the exported trace.

**Acceptance Scenarios**:

1. **Given** the export setting is not explicitly enabled, **When** a run executes, **Then** no
   trace export occurs.
2. **Given** the export setting is enabled, **When** a run with at least one model call
   executes, **Then** step-level traces, including cost and latency per model call, are
   exported in a widely supported trace format consumable by external tracing tools.
3. **Given** exported trace data, **When** it is compared against what the redactor would strip
   from the local evidence log for the same run, **Then** the exported data has had the same
   redaction applied — nothing sensitive is exported that would not also be written locally.
4. **Given** trace export is enabled, **When** a run executes, **Then** the local evidence log
   is still written exactly as it would be with export disabled, and remains the system's record
   of truth.

---

### Edge Cases

- What happens when an assistant asks to run a workflow name that does not exist, or that
  exists only as a draft? → Refused; draft workflows are not distinguishable from "does not
  exist" in the assistant-visible listing.
- What happens when an assistant supplies a value for an input the workflow does not declare,
  or omits a required non-secret input? → Refused with a clear, typed error before any browser
  action occurs.
- What happens when a risky step was recorded without confirmation but the workflow was later
  approved anyway? → Refused at replay time regardless of approval status; confirmation and
  approval are both required.
- What happens if a hook itself throws partway through (not the action, the hook)? → The action
  is treated as blocked, identically to a hook that deliberately denies.
- What happens if two hooks are registered with the same numeric priority? → Resolved by a
  documented, deterministic tie-breaker (e.g., registration order among equal priorities), not
  left nondeterministic.
- What happens when a discovery run is resumed after the target UI was redeployed with
  structural changes the run cannot reconcile? → A human-decision request is raised; the run
  does not guess and proceed.
- What happens when a reliability-measurement variation itself cannot be constructed (e.g., a
  fault-injection mode unavailable in the current environment)? → That variation is reported as
  not tried, not silently skipped and omitted from the "variations tried" list.
- What happens when the redaction rule set changes (e.g., a new sensitive-field pattern is
  added)? → Both the model-facing scrub and the existing log/artifact scrub pick up the change
  automatically, since both use the same rule set.
- What happens when trace export is enabled but the external tool is unreachable? → The local
  run still completes and the local evidence log is still written; export failure does not fail
  the run.

## Requirements *(mandatory)*

<!--
  Every functional requirement below is tagged with its declared extension ID (EXT-1..EXT-8).
  None map to an existing R*/N*/D* row in docs/requirements-traceability.md — per CLAUDE.md and
  the constitution's Principle XI, that table is read-only ground truth for the original brief
  and is not edited by this extension. These EXT IDs are the traceability mechanism for this
  feature instead, and must be carried into the design write-up as declared extensions.
-->

### Functional Requirements

**EXT-1 — AI assistant access to approved workflows**

- **FR-001**: The system MUST let a connected AI assistant list approved workflows, returning
  each workflow's name, description, and its typed inputs (name, type, and whether each is
  secret).
- **FR-002**: The system MUST let a connected AI assistant run a named approved workflow with
  supplied input values and receive exactly one of the three result shapes the command line
  already produces: success with outputs, an expected business outcome, or a hard failure.
- **FR-003**: The system MUST let a connected AI assistant fetch the report of any earlier run
  by its run ID, returning the same report content a local operator can already retrieve.
- **FR-004**: The system MUST NOT allow an assistant-initiated request to discover a new
  workflow, approve a draft workflow, or change the allowlist or any safety setting.
- **FR-005**: Draft (unapproved) workflows MUST be absent from everything an assistant can list
  or run.
- **FR-006**: Every assistant-initiated run MUST pass through the same safety checks (allowlist
  enforcement, risk classification, confirmed-and-approved gating for risky steps) as a
  locally-initiated run, with no separate or weaker check.
- **FR-007**: The system MUST refuse an assistant-supplied value for any input declared secret,
  and that refusal MUST NOT echo the supplied value back in any form.
- **FR-008**: Secret input values MUST be resolved only from the machine's environment, never
  accepted through the assistant interface.
- **FR-009**: When a run needs a human decision, an assistant fetching that run's status or
  report MUST receive an unambiguous "needs a human" response that identifies the run and
  directs the operator to the existing operator console, without the assistant process hanging
  or crashing.
- **FR-010**: No model call MUST occur during a replay, including a replay started by an
  assistant.
- **FR-011**: The system MUST allow only one run to use the shared browser session at a time; a
  second run request received while one is in progress MUST receive an unambiguous "busy"
  response rather than blocking, queuing silently, or interfering with the in-progress run.
- **FR-012**: Contract tests MUST pin the exact assistant-facing tool names, their input and
  output shapes, and their error cases (including the refused-secret, needs-a-human, and busy
  cases).
- **FR-013**: The repository MUST document how to connect this system to Claude Desktop and to
  Claude Code.
- **FR-013a**: The assistant-facing connection MUST use the same local trust boundary as the
  command-line interface — no additional login, token, or API-key check is introduced; whoever
  can invoke the system locally can connect an assistant to it.

**EXT-5a — Pluggable hooks around every action**

- **FR-014**: The safety check, the redaction, and the audit log MUST each run as a hook that
  executes before and/or after every action, in both discovery and replay.
- **FR-015**: Each of the safety check, redaction, and audit-log concerns MUST have exactly one
  implementation, shared by discovery and replay and by every hook invocation point — no
  duplicate implementation of any of the three.
- **FR-016**: A hook MUST be able to block the action it wraps.
- **FR-017**: Hooks MUST execute in a defined, predictable order for a given action, determined
  by an explicit numeric priority declared at registration (ascending order); the three
  built-in hooks (safety check, redaction, audit log) MUST have fixed default priorities so a
  newly added hook only needs to choose a priority relative to them, without editing the
  built-ins' registration.
- **FR-018**: A new hook MUST be addable without editing the discovery loop's or replay
  executor's core logic.
- **FR-019**: If a hook itself raises an error while running, the action it wraps MUST be
  treated as blocked, not allowed to proceed.

**EXT-5b — Resumable discovery**

- **FR-020**: A discovery run that crashes, is interrupted, or is explicitly paused MUST be
  resumable from its last completed step.
- **FR-021**: Resumable state MUST preserve progress, recent history, remaining step and time
  budgets, and any pending human-approval state.
- **FR-022**: Resuming a discovery run MUST NOT re-execute any step already completed before the
  interruption.
- **FR-023**: No secret value MUST ever be present in saved resume state.
- **FR-024**: If the live UI's state cannot be confirmed to match the state the run left off at,
  the system MUST raise a request for a human decision rather than proceeding with the next
  planned action.

**EXT-5c — Trajectory evaluation**

- **FR-025**: The system MUST provide one command that runs discovery for the same goal N times
  (N ≥ 10) and scores each run by its full sequence of steps, not only its final state.
- **FR-026**: The trajectory report MUST include steps-to-goal (median and spread), the
  distribution of stop reasons across runs, the goal-reached rate, and the count of wasted
  steps, where a step is wasted if it repeats the immediately preceding action and target, or
  if the observation captured after the action is unchanged from the observation captured
  before it.
- **FR-027**: A baseline trajectory report MUST be captured using runs executed before the
  EXT-5a and EXT-5b changes land, so that any later before/after claim is backed by measured
  runs on both sides.
- **FR-028**: Any before/after claim about discovery efficiency made in the design write-up
  MUST cite measured trajectory reports and state the result honestly, regardless of whether it
  shows improvement or regression.

**EXT-2 — Pre-model redaction**

- **FR-029**: Sensitive values present in a page observation MUST be scrubbed before that
  observation is sent to the model, using the same redaction rule set already applied to logs
  and artifacts.
- **FR-030**: The agent MUST remain able to complete its goal after an observation has been
  scrubbed for model consumption (the scrub preserves the structural information needed to act).
- **FR-031**: Every run summary (discovery or replay) MUST report the number of fields redacted
  during that run.

**EXT-3 — Reusable workflows with declared inputs**

- **FR-032**: When saving a discovery run as a workflow, the operator MUST be able to designate
  any subset of the values typed during that run as named, typed inputs.
- **FR-033**: Each declared input MUST have a name, a type, and a flag indicating whether it is
  secret.
- **FR-034**: A saved workflow with declared non-secret inputs MUST be replayable with different
  values for those inputs, with each replay using the supplied value rather than the literal
  value typed during discovery.
- **FR-035**: A declared secret input's value MUST never be accepted on the command line and
  MUST never be written to disk (artifact or evidence); it MUST be resolved from the
  environment at replay time.

**EXT-4 — Reliability measurement across UI variations**

- **FR-036**: The system MUST provide one command that replays a chosen set of approved
  workflows against a chosen set of UI variations (at minimum: relabeled controls, reordered
  fields, injected faults, and slow loads), each combination repeated a configured number of
  times, with no model call made at any point.
- **FR-037**: The reliability report MUST state the success rate overall, broken down per
  workflow, and broken down per variation, keeping expected business outcomes separate from
  hard failures.
- **FR-038**: The command MUST be able to fail (report failure) when the measured overall
  success rate falls below a configured threshold.
- **FR-039**: The reliability report MUST explicitly list every variation actually exercised, so
  the reported success rate cannot be read as covering more than what was tried.

**EXT-6 — Standard observability export (optional)**

- **FR-040**: Step-level trace export, including cost and latency per model call, MUST be
  available in a widely supported trace format consumable by external tracing tools, but MUST
  be off by default.
- **FR-041**: The local evidence log MUST remain the system's record of truth regardless of
  whether trace export is enabled, and MUST be written identically whether or not export is
  enabled.
- **FR-042**: Exported trace data MUST pass through the same redaction rule set as every other
  write path before leaving the system.

### Key Entities *(include if feature involves data)*

- **Assistant Run Request**: What a connected assistant sends to run a workflow — a workflow
  name and a set of non-secret input values. Carries no secret values and no allowlist/approval
  override.
- **Run Report**: The retrievable record of a completed or in-progress run, addressable by run
  ID, consistent whether fetched by a local operator or an assistant (minus anything an
  assistant is barred from seeing — there is nothing a local operator sees that an assistant
  does not, beyond secrets, which neither sees).
- **Workflow Input Declaration**: A named, typed input on a saved workflow, with a flag for
  whether it is secret; replaces a literal value that was typed during the discovery run that
  produced the workflow.
- **Hook**: A unit of pluggable behavior that runs before or after an action during discovery or
  replay, ordered by an explicit numeric priority declared at registration, able to block the
  action; the safety check, redactor, and audit logger are each expressed as exactly one hook
  implementation with a fixed default priority.
- **Discovery Checkpoint (resume state)**: The preserved progress of an interrupted discovery
  run — completed steps, recent history, remaining budgets, and pending human-approval state —
  excluding any secret value.
- **UI Variation**: A named alteration of the target surface used for reliability measurement
  (relabeled control, reordered field, injected fault, slow load), tracked by name so a
  reliability report can state exactly which variations were tried.
- **Trajectory Report**: The scored output of running discovery repeatedly for one goal —
  steps-to-goal median/spread, stop-reason distribution, goal-reached rate, and wasted-step
  count (a step repeating the immediately preceding action/target, or producing no observable
  change) — as distinct from a single run's pass/fail outcome.
- **Trace Export Record**: A step-level, redacted record of a run (including per-model-call cost
  and latency) emitted only when export is enabled, in addition to — never instead of — the
  local evidence log.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A connected AI assistant can list approved workflows, run one by name, and fetch
  an earlier run's report by ID, using exactly three distinct request types, each pinned by a
  passing contract test that also covers the refused-secret, needs-a-human, and busy error
  cases.
- **SC-002**: The existing no-model-import boundary test for the replay path continues to pass
  unchanged after this feature lands, including for replays started by an assistant.
- **SC-003**: Every run summary produced during verification reports a redaction count, with at
  least one verification run showing a count greater than zero.
- **SC-004**: At least one previously discovered workflow is successfully replayed twice using
  two different sets of input values, including at least one secret input resolved from the
  environment rather than disk or the command line.
- **SC-005**: A reliability report is produced covering at least two approved workflows across
  at least two UI variations, each repeated at least twice, with every variation tried listed by
  name in the report.
- **SC-006**: A trajectory report is produced covering at least 10 discovery runs for one goal,
  including steps-to-goal median/spread, stop-reason distribution, goal-reached rate, and
  wasted-step count — both as a pre-change baseline and as a post-change comparison.
- **SC-007**: A discovery run that is killed mid-execution is resumed and reaches completion
  without re-executing any step that had already completed before the kill.
- **SC-008**: A new hook can be registered and exercised (including a hook that blocks an
  action) without any change to the discovery loop's or replay executor's core logic.

## Assumptions

- The "AI assistant" integration point (Item 1 / EXT-1) is reachable over a standard,
  tool-calling connection mechanism already supported by Claude Desktop and Claude Code (for
  example, the Model Context Protocol) — this spec describes the required list/run/fetch
  behavior and its constraints, not the wire protocol; the connection mechanism itself is a
  planning-phase decision.
- "List approved workflows" returns the latest approved version of each named workflow, matching
  what a local `capabilities` listing already surfaces for approved artifacts.
- The reliability command's repeat count, variation set, and failure threshold are
  operator-configurable with sensible defaults, rather than fixed constants.
- UI variations for reliability measurement build on the existing per-institution override
  mechanism already in the system (relabeling/reordering), extended with new fault-injection and
  slow-load variation kinds; no new target application is introduced.
- The baseline trajectory report required by EXT-5c is captured from the system as it exists
  immediately before EXT-5a's hooks and EXT-5b's resumability land, using the same goal and
  target used for the post-change comparison, so the two reports are comparable.
- "A widely supported trace format" for EXT-6 means an existing, broadly adopted trace
  export format (such as OpenTelemetry's), not a bespoke one invented for this feature; the
  specific format is a planning-phase decision, this spec only requires that it be import-ready
  for common external tracing tools (e.g., Langfuse) and that it carry cost and latency per
  model call.
- All of EXT-1 through EXT-6 are additive: no existing CLI command, artifact schema field,
  discovery/replay behavior, or passing test from `specs/001-computer-use-automation` is removed
  or changed in a way that breaks it. Where new optional fields are needed (e.g., a workflow
  input declaration, a hook registration), they default to today's behavior when absent.
- Desktop support, multi-tenant/network-exposed authentication, subagents, and replacing the
  filesystem-backed store remain out of scope, consistent with the brief's existing anti-goals
  and this feature's explicit out-of-scope list.
