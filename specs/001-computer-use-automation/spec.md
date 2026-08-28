# Feature Specification: Computer-Use Automation for Legacy Back-Office Applications

**Feature Branch**: `001-computer-use-automation`

**Created**: 2026-08-22

**Status**: Draft

**Input**: User description: "Build a computer-use automation system for legacy back-office
applications that have no API. An LLM discovers how to accomplish a goal by driving a live
mock legacy credit-union servicing console; the successful run is distilled into a typed,
versioned capability artifact; that artifact is thereafter replayed deterministically with
no model in the decision loop. The system must also escalate to a human when it cannot
safely proceed, enforce safety/allowlist guardrails throughout, produce evidence for every
run, and generalize across a second, differently-branded instance of the same target
application via a thin override layer, without re-recording."

## Clarifications

### Session 2026-08-22

- Q: How is a capability identified/looked up for replay? → A: The operator supplies (or
  confirms a system-suggested) short name at discovery time; that name is the stable lookup
  key used for replay.
- Q: Who/what moves an artifact from draft to approved review state? → A: An explicit human
  approval action via the operator interface; approval is never automatic.
- Q: What happens when discovery is re-run for a capability name that already exists? → A: A
  new draft version is created under that name; the prior approved version keeps serving
  replays until the new draft is itself approved.
- Q: What counts as "no measurable progress" for the dead-end stopping condition? → A: No
  observable screen-state change (or a repeated/cyclic state already seen) across a bounded
  number of consecutive actions.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Discover and Record a Reusable Capability (Priority: P1)

An operator gives the system a natural-language goal and a target entry point (for example,
"look up member 12345 and read their current savings balance"). The system uses an LLM to
work out how to accomplish the goal by actually driving the live target application —
observing what's on screen, deciding what to do, and acting — until the goal is achieved or
it gives up. On success, it produces a typed, versioned, human-readable artifact describing
the flow it discovered: what to do, how to find each control on screen, what inputs the
capability takes, what outputs it returns, and how to tell it succeeded.

**Why this priority**: Without a discovery run that produces a real artifact, there is
nothing to replay, escalate from, or reuse. This is the origin of every other capability in
the system and the first thing that must work end to end.

**Independent Test**: Point the system at the mock servicing console with the goal "look up
member 12345 and read their current savings balance" and no pre-existing artifact. Confirm
it drives the live application to completion and writes out an artifact that a person can
read and understand without watching the run.

**Acceptance Scenarios**:

1. **Given** a natural-language goal and a target entry point, **When** the operator starts a
   discovery run, **Then** the system repeatedly observes the current screen, decides on one
   action, and performs it against the live application, and every decision is recorded along
   with the reasoning behind it.
2. **Given** a discovery run that reaches the goal's success condition, **When** the run ends,
   **Then** the system emits one versioned artifact containing the ordered steps, at least two
   independent identifying signals per targeted control ranked by expected robustness, the
   typed input parameters (e.g., member ID) with validation rules, the typed outputs and their
   shape, a per-step checkpoint plus an overall success condition, the known business outcomes
   the flow can produce, and which target application and version it was recorded against.
2a. **Given** an emitted artifact, **When** a human reviewer or a calling agent reads it,
   **Then** both can determine what the capability does, what it needs as input, and what it
   returns, without needing the original model transcript.
3. **Given** a discovery run that exceeds its step budget, exceeds its wall-clock timeout, or
   produces no observable screen-state change (or repeats a screen state already seen) across
   a bounded number of consecutive actions, **When** that stopping condition is reached,
   **Then** the run ends without producing an approved artifact, and the reason it stopped is
   recorded.
4. **Given** a successfully produced artifact, **When** it is inspected, **Then** it carries a
   schema version, a content hash, and a review state of draft (not yet approved for
   unattended replay).

---

### User Story 2 - Replay a Capability Deterministically (Priority: P1)

An operator (or, in production, a calling AI agent) invokes a previously recorded capability
by name with a set of typed parameters — no natural language, no model involved in any
decision. The system re-runs the exact recorded flow against the live application, resolves
each on-screen control using its recorded identifying signals, verifies each checkpoint
before moving on, and returns a structured result: either success with the declared outputs,
a named business outcome (such as "no such member"), or a clearly explained failure.

**Why this priority**: Deterministic replay with no model in the loop is the actual
production path and the core promise of the system — a recording that only ever "works when
watched" delivers no value. It is tied for top priority with discovery because a capability
artifact that cannot be replayed is inert.

**Independent Test**: Using the artifact produced in User Story 1, replay it with parameter
`member_id=12345` against the live mock console with no LLM available at runtime, and confirm
it returns the member's savings balance in the declared output shape.

**Acceptance Scenarios**:

1. **Given** a saved capability artifact and a valid set of typed parameters, **When** the
   operator triggers a replay, **Then** the system executes the recorded steps in order with
   no LLM call at any point in the decision loop.
2. **Given** a step whose target has multiple recorded identifying signals, **When** replay
   resolves that target, **Then** it tries the signals in order of recorded robustness,
   requires the match to be unambiguous, and records which signal succeeded; if a
   lower-priority signal is what matched, the result is flagged as a drift warning rather than
   treated as a failure.
3. **Given** a step with a declared checkpoint, **When** the action for that step completes,
   **Then** the system verifies the checkpoint before proceeding to the next step, and never
   assumes an action worked without checking.
4. **Given** a replay that completes successfully, **When** the run ends, **Then** the caller
   receives the declared typed outputs.
5. **Given** a replay that reaches an on-screen state matching a known, named business outcome
   (e.g., "member not found"), **When** that state is detected, **Then** the result reports
   that outcome's stable code and description rather than reporting a failure.
6. **Given** a replay that hits a condition covered by a recorded, bounded recovery policy
   (e.g., dismissing a known interstitial, retrying a transient slow load), **When** that
   condition occurs, **Then** the system applies the recovery within its bounded budget and
   continues, or gives up and reports a hard failure if the budget is exhausted.
7. **Given** a replay that hits a condition with no matching business outcome or recovery
   policy, **When** that happens, **Then** the run stops and the result states which step was
   running, what was expected, and what was actually observed.

---

### User Story 3 - Enforce Safety Guardrails on Every Action (Priority: P2)

Before any action is taken — during discovery or replay — the system checks it against an
explicit, configurable allowlist of permitted destinations and permitted action types, and
classifies the action as safe/reversible or risky/irreversible. Risky actions are handled
conservatively: they require a human's explicit confirmation the first time they're
discovered, and can only run unattended during replay if that exact step was confirmed by a
human when the artifact was recorded and the artifact has been approved. Nothing that touches
credentials, tokens, or full personal data is ever written to an artifact, a log, or evidence
in unredacted form.

**Why this priority**: This is a regulated financial back-office context; guardrails are a
hard requirement for the system to be trustworthy at all, but they are a constraint applied
on top of discovery and replay rather than a capability that delivers value on its own — it
depends on User Stories 1 and 2 existing first.

**Independent Test**: Configure the allowlist to exclude the sub-account creation flow's
submit step, then attempt a discovery run that would reach it, and confirm the system refuses
to act on that step and records why. Separately, run any discovery or replay and inspect the
resulting logs/artifact to confirm no credential, token, or full personal data value appears
anywhere in them.

**Acceptance Scenarios**:

1. **Given** a configured allowlist of permitted destinations and action types, **When** the
   system is about to take any action in discovery or replay, **Then** it checks that action
   against the allowlist first and refuses to proceed if the action falls outside it.
2. **Given** an action classified as risky/irreversible (e.g., submitting the new sub-account
   form) encountered during discovery, **When** the system reaches that point, **Then** it
   pauses and requires explicit human confirmation before performing it.
3. **Given** an approved artifact whose risky step was human-confirmed at recording time,
   **When** that artifact is replayed, **Then** the risky step may run unattended as part of
   the replay.
4. **Given** an artifact recorded from a run where a risky step was never confirmed by a
   human, **When** an attempt is made to replay it unattended, **Then** the system refuses to
   run that step unattended.
5. **Given** any data written to an artifact, a log file, or evidence, **When** that data
   would include a credential, token, or full personal data value, **Then** the value is
   redacted before it is written, and artifacts reference secrets symbolically instead of
   containing their values.

---

### User Story 4 - Escalate to a Human and Hand Back Control (Priority: P2)

When the system cannot safely continue on its own — discovery is stuck, replay hits a
condition it has no recovery policy for, or an irreversible step needs a person's judgment —
it raises an intervention request carrying everything a human needs to act: which capability
and goal is running, the current step, the current on-screen state and a screenshot, and why
it stopped. A human then takes over the *same* live session (not a fresh one), does what's
needed, and explicitly hands control back. The system never assumes the screen is in the
state it left it in — it re-observes and re-verifies its checkpoint before resuming. What the
human did is captured as evidence.

**Why this priority**: Escalation is what makes it safe to let discovery and replay run
unattended at all — without it, any stuck or ambiguous state would either hang forever or
force blind, risky progress. It depends on discovery and replay existing to have something to
escalate from.

**Independent Test**: Trigger a fault (e.g., an unexpected confirmation dialog appearing
mid-flow) during a replay, confirm the system raises an intervention request with full
context rather than crashing or guessing, manually resolve the dialog via the operator
surface, hand control back, and confirm the run re-verifies its checkpoint and resumes rather
than blindly continuing.

**Acceptance Scenarios**:

1. **Given** a discovery run making no progress, or a replay hitting a condition with no
   matching business outcome or recovery policy, **When** that state is detected, **Then** the
   system raises an intervention request containing the capability/goal, the current step, the
   current screen state and a screenshot, and the specific reason it stopped.
2. **Given** an open intervention request, **When** a human picks it up via the operator
   surface, **Then** they are operating the same live session the automation was using, and
   the automation is prevented from acting while the human holds control.
3. **Given** a human has finished acting on the session, **When** they hand control back,
   **Then** control reverts explicitly to the automation, and at every moment it is knowable
   which party — human or automation — currently holds control.
4. **Given** control has just returned to the automation, **When** it resumes, **Then** it
   re-observes the current screen state and re-verifies its checkpoint before taking any
   further action, rather than assuming the state it left.
5. **Given** a completed handoff, **When** the run's evidence is reviewed, **Then** it includes
   a before-and-after comparison of the screen state across the handoff and the human's own
   note about what they did.
6. **Given** an open intervention request, **When** the human decides the run cannot be
   completed, **Then** the operator surface lets them abort or fail the run explicitly (in
   addition to resuming it).

---

### User Story 5 - Reuse a Capability Across a Second Institution (Priority: P3)

A capability recorded against one branded instance of the target application is replayed
successfully against a second instance of the same underlying application that has different
branding, different labels, and a slightly different layout — standing in for a second
institution running the same vendor product — using a small, targeted override layer instead
of re-recording the flow from scratch.

**Why this priority**: This demonstrates that the system's abstractions generalize across
institutions rather than being single-tenant by construction, which the brief calls out as an
architectural concern — but it is a demonstration of reuse built on top of a capability that
already works standalone (User Stories 1 and 2), not a load-bearing capability on its own.

**Independent Test**: Take the artifact produced against the first console variant in User
Story 1/2, apply an override for the second, re-branded console variant, replay it, and
confirm it completes successfully and returns correctly typed outputs without any change to
the originally recorded flow.

**Acceptance Scenarios**:

1. **Given** an artifact recorded against one target application variant, **When** a
   per-institution override is supplied for a second variant of the same underlying
   application, **Then** the override can patch individual control targets or business-outcome
   definitions without requiring the flow to be re-recorded.
2. **Given** the overridden configuration, **When** the artifact is replayed against the
   second, differently-branded variant, **Then** the replay completes successfully and returns
   the declared outputs, using the overridden identifying signals where provided.
3. **Given** the same artifact and no override, **When** it is replayed against the second
   variant, **Then** the system either resolves controls correctly on its own or reports a
   clear drift/mismatch rather than silently acting on the wrong control.

---

### Edge Cases

- Search yields "no such member": the system must report this as a named business outcome,
  not a failure (User Story 2).
- A submitted form fails field validation: the system must recognize and report the specific
  validation error rather than treating the page as an unexpected state.
- A permission-denial screen appears: the system must recognize this as a distinct business
  outcome or hard failure rather than retrying blindly.
- The session expires mid-flow and the app redirects to a login/expired-session screen: the
  system must detect this and either apply a bounded recovery policy or escalate — it must
  never silently keep acting as if still authenticated.
- A page loads slowly or fails to load: the system must apply a bounded wait/retry policy and
  escalate or fail cleanly once that budget is exhausted, never hang indefinitely.
- An unexpected confirmation dialog appears mid-flow with no matching recorded step: the
  system must not blindly dismiss or accept it — this is a designed trigger for escalation.
- A recorded control's highest-robustness identifying signal fails to match but a
  lower-priority signal matches unambiguously: replay proceeds but flags a drift warning.
- A recorded control's signals match more than one on-screen element: replay must treat this
  as ambiguous and stop rather than guessing which one is correct.
- A human takes control during escalation and the underlying screen state changes: the system
  must re-observe and re-verify its checkpoint before resuming, never assume the pre-handoff
  state still holds.
- An action needed to reach the goal falls outside the configured allowlist: the system must
  refuse it in both discovery and replay, with no exception path.
- Two parties attempt to act on the same session at once: the party that does not currently
  hold control must be prevented from acting.

## Requirements *(mandatory)*

### Functional Requirements

**Discovery**

- **FR-001**: System MUST accept a natural-language goal plus a target entry point as input
  to start a discovery run. *(R1.1)*
- **FR-002**: System MUST run an LLM-driven observe → decide → act loop that genuinely
  interacts with the live target application (clicking, typing, navigating, and reading
  resulting state back) until the goal's success condition is met or a stopping condition is
  reached. *(R1.2, R1.4)*
- **FR-003**: System MUST stop a discovery run when any of the following is reached: a
  configured maximum step count, a configured wall-clock timeout, or a detected dead end where
  a bounded number of consecutive actions produce no observable change in screen state, or
  repeat a screen state already seen earlier in the run. *(R1.3)*
- **FR-004**: System MUST base its perception of the current screen primarily on a semantic,
  structural representation of the UI (not raw pixels alone), using a visual snapshot only as
  supporting context — because target surfaces are not guaranteed to expose clean markup.
  *(R1.5)*
- **FR-005**: System MUST record every decision the model makes during discovery together with
  the reasoning stated for that decision. *(R1.2)*

**Capability artifact**

- **FR-006**: System MUST, after a successful discovery run, produce one typed, serializable,
  human-readable, versioned artifact describing the reusable flow, decoupled from the raw
  model transcript. *(R2.1, R2.8)*
- **FR-007**: The artifact MUST express the ordered steps and actions that make up the flow.
  *(R2.2)*
- **FR-008**: The artifact MUST express, for each targeted control, multiple independent
  identifying signals ordered by expected robustness, rather than a single fragile locator.
  *(R2.3)*
- **FR-009**: The artifact MUST express the typed input parameters the capability accepts per
  invocation (e.g., a member ID), including validation rules for each. *(R2.4)*
- **FR-010**: The artifact MUST express the typed outputs the capability extracts and their
  shape. *(R2.5)*
- **FR-011**: The artifact MUST express a checkpoint condition for each step and an overall
  success condition for the capability. *(R2.6)*
- **FR-012**: The artifact MUST express the known business outcomes the flow can legitimately
  produce, each with a stable code and a description of the on-screen state that indicates it.
  *(R2.6, R3.5)*
- **FR-013**: The artifact MUST express bounded recovery policies for conditions that can be
  safely handled without stopping the run. *(R3.6)*
- **FR-014**: The artifact MUST record which target application and version it was recorded
  against. *(R2.7)*
- **FR-015**: The artifact MUST be understandable, without access to the original run, by both
  a human reviewer (what the capability does, what it needs, what it returns) and a calling
  agent (how to invoke it and interpret its result). *(R2.7)*
- **FR-016**: The artifact MUST carry a schema version, a content hash, and a review state
  (at minimum draft and approved). *(R2.7)*
- **FR-017**: The artifact MUST carry a short, human-chosen capability name, supplied by the
  operator (or confirmed from a system-suggested default) at discovery time, that serves as
  the stable lookup key used to invoke it during replay. *(R2.7)*
- **FR-018**: System MUST support a per-institution override layer that patches individual
  control targets or business-outcome definitions for a given artifact without requiring the
  underlying flow to be re-recorded. *(R7.2)* Extended in implementation to also patch a
  per-step checkpoint's condition and the overall success condition — see `data-model.md`'s
  `InstitutionOverride` and `/REPORT.md` Heterogeneity & multi-tenant: once a checkpoint is
  built from real on-screen content (not a `<frameset>`-app-trivial `url_matches`), it is
  exactly as institution-specific as the `outcome_overrides` free-text matching this
  requirement already anticipates, so the same patch point is needed at the per-step/overall
  level to keep this requirement's "without requiring the underlying flow to be re-recorded"
  guarantee real.
- **FR-049**: When a discovery run succeeds under a capability name that already has a saved
  artifact, System MUST save the result as a new draft version under that same name rather
  than overwriting the existing artifact; the previously approved version, if any, MUST
  continue to be the version served to replay requests until the new draft is separately
  approved. *(R2.7)*

**Deterministic replay**

- **FR-019**: System MUST replay a saved artifact against the live target application using a
  supplied set of typed parameters, with no LLM call occurring at any point in the replay
  decision loop. *(R3.1)*
- **FR-020**: Replay MUST resolve each step's target by trying its recorded identifying
  signals in order of recorded robustness, MUST require the resolved match to be unambiguous,
  and MUST record which signal succeeded. *(R3.2)*
- **FR-021**: Replay MUST treat a match found via a lower-priority signal as a drift warning
  on an otherwise successful step, not as a failure. *(R3.2)*
- **FR-022**: Replay MUST verify each step's checkpoint before proceeding to the next step and
  MUST NOT assume an action succeeded without that verification. *(R3.3)*
- **FR-023**: Replay MUST return the artifact's declared outputs to the caller on success.
  *(R3.4)*
- **FR-024**: Replay's result MUST distinguish exactly three outcome categories: an expected
  business outcome (with its stable code), a hard failure, or success with outputs — a
  business outcome MUST NOT be reported as a failure. *(R3.5, R3.7)*
- **FR-025**: When a runtime condition matches a recorded bounded recovery policy, replay MUST
  apply that recovery within its bounded budget and continue; if the budget is exhausted
  without resolving the condition, replay MUST report a hard failure rather than retry
  indefinitely. *(R3.6)*
- **FR-026**: A hard failure result MUST state which step was executing, what was expected at
  that step, and what was actually observed. *(R3.7, R3.8)*

**Safety and policy**

- **FR-027**: System MUST enforce an explicit, configurable allowlist covering both permitted
  destinations and permitted action types, checked before every action taken in both discovery
  and replay. *(R4.1, R4.2)*
- **FR-028**: System MUST classify every action as safe/reversible or risky/irreversible.
  *(R4.3)*
- **FR-029**: A risky/irreversible action encountered during discovery MUST require explicit
  human confirmation before it is performed. *(R4.3)*
- **FR-030**: A risky/irreversible step MAY run unattended during replay only if that exact
  step was human-confirmed when the artifact was recorded and the artifact is in the approved
  review state; otherwise replay MUST refuse to run it unattended. *(R4.3)*
- **FR-031**: System MUST NOT persist credentials, tokens, or full personal data into
  artifacts, logs, or evidence; any such data MUST be redacted before it is written, and
  artifacts MUST reference secrets symbolically rather than containing their values. *(R4.4)*

**Evidence and observability**

- **FR-032**: Every discovery run, replay run, and escalation MUST produce a structured,
  machine-readable log of what was done and why. *(R5.1)*
- **FR-033**: Every failure and every escalation point MUST additionally capture a richer
  signal — at minimum a screenshot and a snapshot of the observed screen state at that moment.
  *(R5.2)*

**Human escalation and control handoff**

- **FR-034**: System MUST detect a stuck or blocked state — discovery making no progress, or
  replay hitting a condition with no matching business outcome or recovery policy — and raise
  an intervention request rather than guessing or hanging. *(R6.1)*
- **FR-035**: An intervention request MUST carry the capability/goal, the current step, the
  current screen state and a screenshot, and the specific reason the system stopped. *(R6.2)*
- **FR-036**: A human resolving an intervention request MUST operate the same live session the
  automation was using, not a newly started one. *(R6.3)*
- **FR-037**: At any moment, exactly one party — the automation or the human — MUST hold
  control of the session, this MUST be determinable at all times, and the party that does not
  hold control MUST be prevented from acting on the session. *(R6.7, R6.3)*
- **FR-038**: When a human explicitly hands control back, the run MUST be able to resume or
  complete from that point. *(R6.4)*
- **FR-039**: Upon regaining control, the system MUST re-observe the current screen state and
  re-verify its checkpoint before taking any further action — it MUST NOT assume the state it
  left is still current. *(R6.4)*
- **FR-040**: The evidence for a run that included a handoff MUST include a before-and-after
  comparison of the screen state across the handoff and a note recorded by the human about
  what they did. *(R6.5, R6.6)*
- **FR-041**: The operator-facing surface used to resolve an intervention MUST, at minimum,
  display the intervention's context and offer the human the ability to resume, abort, or fail
  the run.

**Operator interface**

- **FR-042**: System MUST provide an operator-facing interface to: start a discovery run
  against a goal and target; list and inspect saved capability artifacts; replay a saved
  capability with typed arguments; and view run history and evidence for past runs.
- **FR-048**: The operator-facing interface MUST provide an explicit approval action that a
  human reviewer uses to move a capability artifact from draft to approved review state; an
  artifact MUST NOT become approved automatically (e.g., merely by replaying successfully),
  and only an approved artifact may run a human-confirmed risky/irreversible step unattended.
  *(R2.7, R4.3)*

**Target application (test surface)**

- **FR-043**: System MUST ship a self-contained mock legacy credit-union servicing console,
  runnable without any external/live service, that supports: searching for a member by ID;
  viewing a member detail page with account balances; and opening a new sub-account through a
  multi-field form ending in a confirmation screen.
- **FR-044**: The mock console's markup and structure MUST deliberately resemble legacy
  enterprise software (server-rendered pages, an iframe/frameset, table-based layout,
  non-semantic markup, inline event handlers, no test identifiers), so that the automation
  cannot rely on modern, developer-friendly selectors.
- **FR-045**: The mock console MUST expose a switchable fault-injection control able to
  produce, on demand: a "no such member" result, a field validation error, a permission
  denial, an expired-session redirect, a slow or failed page load, and an unexpected
  confirmation dialog appearing mid-flow.
- **FR-046**: System MUST ship a second variant of the mock console with different branding,
  different labels, and a slightly different layout, standing in for a second institution
  running the same underlying vendor product, for use in User Story 5.
- **FR-047**: The mock console and any accompanying sample data MUST contain no real
  credentials and no real personal data.

**Surface abstraction**

- **FR-050**: System MUST perceive and act on the target application surface through a
  single, narrow interface that is independent of the underlying surface technology, and
  the recorded capability flow MUST be expressed entirely in terms of that interface —
  never encoding assumptions specific to one rendering technology — so that the same flow
  representation is designed to extend, without changing its shape, to other surface
  types such as a legacy server-rendered web application or a native desktop application.
  *(R7.1)*

**Non-negotiable constraints**

- **FR-051**: At least one discovery run exercised by this system MUST be a genuine
  LLM-driven run against the live target application — not a scripted or hand-authored
  substitute for the model's decisions — and the full evidence for that run (structured
  log, screenshots, and observation snapshots) MUST be committed under `/evidence/` in
  the repository. *(N1)*
- **FR-052**: Beyond containing no real credentials or personal data (FR-047), if any
  target application other than the shipped mock console is ever used, it MUST NOT
  violate that target's terms of service; the shipped mock console satisfies this by
  construction, since it is a self-contained fixture with no live third-party dependency.
  *(N2)*
- **FR-053**: Any component of this system that is deliberately mocked, stubbed, or
  simplified relative to a full production capability MUST be an intentional, documented
  decision — stating the reason and, where applicable, what a production replacement
  would be — never an unstated or silent gap. *(N3)*

**Deliverables**

- **FR-054**: System MUST ship a `/README.md` documenting setup and configuration,
  including any keys or configuration required (e.g., an LLM API key), and how to run
  the system, or as much of it as possible, without any live external service. *(D1)*
- **FR-055**: `/README.md` MUST include a demo path giving the exact commands to run a
  discovery goal against the target application and then replay the resulting capability
  artifact. *(D2)*
- **FR-056**: System MUST ship a `/REPORT.md`, approximately one to three pages, using
  exactly these seven headings, in this order, verbatim: Architecture; Artifact schema;
  Determinism & error handling; Heterogeneity & multi-tenant; Escalation & handoff;
  Safety; Cuts. *(D3)*
- **FR-057**: `/evidence/` MUST contain at least one saved example capability artifact.
  *(D4)*
- **FR-058**: `/evidence/` MUST contain logs from at least one discovery run. *(D5)*
- **FR-059**: `/evidence/` MUST contain logs from at least one replay run. *(D6)*
- **FR-060**: `/evidence/` MUST contain logs from at least one replay run that hits an
  error or exceptional state, showing how the system detects and reports it. *(D7)*
- **FR-061**: This system MUST be delivered as a public git repository. *(D8)*

### Key Entities

- **Capability Artifact**: The typed, versioned, reviewable record of a discovered flow —
  a short human-chosen name (the lookup key used to invoke it during replay, shared across
  all versions recorded under that name), steps, control-identifying signals, input
  parameters, output shape, checkpoints, known business outcomes, recovery policies, source
  application/version, schema version, content hash, and review state (draft/approved). A
  replay request resolves to the current approved version under the requested name unless the
  caller pins a specific version.
- **Institution Override**: A small, targeted patch layered onto a capability artifact that
  substitutes control-identifying signals or business-outcome definitions for a different
  target-application variant, without altering the recorded flow itself.
- **Discovery Run**: One LLM-driven attempt to accomplish a stated goal against a live target,
  producing a decision log (action + stated reasoning per step) and, on success, a capability
  artifact.
- **Replay Run**: One deterministic, model-free execution of a capability artifact against a
  live target with a specific set of input parameters, producing a structured result.
- **Replay Result**: The outcome of a replay run — exactly one of: success with declared
  outputs, a named business outcome with its stable code, or a hard failure naming the step,
  the expectation, and the observation.
- **Policy / Allowlist**: The configurable set of permitted destinations and permitted action
  types, plus the safe/reversible vs. risky/irreversible classification applied to every
  candidate action.
- **Intervention Request**: The record raised when the system cannot safely proceed —
  capability/goal, current step, current screen state and screenshot, and stated reason.
- **Session / Control State**: The live connection to the target application and the record of
  which party — automation or human — currently holds control of it.
- **Evidence**: The structured log plus supporting screenshots/state snapshots produced for
  every run, and additionally for every failure, escalation, and handoff.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: At least one goal, given only as natural language plus a target entry point, is
  completed end to end by a genuine LLM-driven discovery run against the live mock console,
  with no scripted or hand-authored flow substituted for the model's decisions.
- **SC-002**: The capability artifact produced from that run can be replayed to completion by
  a person unfamiliar with the discovery run, using only the artifact and its documented input
  parameters, with zero calls to a language model occurring during that replay.
- **SC-003**: Every one of the six injected fault conditions (no such member, field validation
  error, permission denial, expired session, slow/failed load, unexpected mid-flow dialog),
  when triggered during a replay, produces a result that correctly identifies which of the
  three outcome categories it is (business outcome, recoverable-then-continued, or hard
  failure) rather than being reported as an undifferentiated failure or crash.
- **SC-004**: When an intervention is triggered, a human can resolve it through the operator
  surface and hand control back, and the run correctly resumes from the live, possibly
  changed, session state rather than replaying blind — demonstrated end to end at least once.
- **SC-005**: An action deliberately excluded from the allowlist is never performed by the
  system, in either discovery or replay, across all recorded evidence.
- **SC-006**: Inspection of every artifact, log, and evidence file produced finds zero
  occurrences of a raw credential, token, or full personal-data value.
- **SC-007**: The capability artifact recorded against the first mock console variant is
  replayed successfully against the second, differently-branded variant using only an
  override layer, with no change to the originally recorded flow.
- **SC-008**: A reviewer with no prior context can read a produced artifact and correctly
  state, in their own words, what the capability does, what input it needs, and what it
  returns.

## Assumptions

- The system is built and demonstrated against exactly one concrete target application family
  (the shipped mock legacy servicing console, in two branded variants); no other real-world
  target integration is in scope for this feature.
- Multi-institution infrastructure beyond the two shipped console variants and the override
  layer (e.g., a tenant registry, bulk artifact management across hundreds of institutions) is
  explicitly out of scope; the architecture must not preclude it, but building it is a
  non-goal per the brief's anti-goals.
- Native desktop application support is out of scope for this feature; the perception/action
  seam is designed so it could be extended to a desktop surface later, but no desktop
  implementation is delivered now.
- "Full real-time co-browsing" for the human escalation surface is out of scope; a minimal
  operator surface that shows intervention context and offers resume/abort/fail is sufficient,
  provided the underlying control-transfer model is real (not simulated).
- Session and control-transfer state is tracked per run; concurrent discovery or replay runs
  against fully independent sessions are not required to coordinate with each other beyond the
  single-writer-per-session guarantee already implied by FR-037.
- Where the brief's fault-injection list and business-outcome list overlap (e.g., "no such
  member" is both an injectable fault and a named business outcome), they are the same
  concept viewed from two sides: the fault-injection control exists to make an otherwise rare
  business outcome reliably reproducible for testing.
