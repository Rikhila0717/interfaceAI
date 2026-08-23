<!--
Sync Impact Report
Version change: 1.1.0 → 1.2.0
Rationale: MINOR bump — materially expanded guidance on an existing principle (II), no
principle removed or redefined, no principle renumbered. Principle II's underlying rule
("the replay execution path must have no import path to an LLM client, directly or
transitively") is unchanged; what changed is making explicit that this holds regardless
of how many concrete LLM provider SDKs exist, since a second provider (a Groq/OpenAI-
compatible fallback client, alongside `google.genai` for Gemini) is being added to
`discovery/`. The principle's text was already generic ("any LLM client"), not literally
naming `google.genai` — this amendment makes that genericness explicit rather than
implicit, and updates the description of the boundary test's enforcement mechanism to
reflect that it now checks a list of forbidden provider-SDK module prefixes, not one
hardcoded name.

Modified principles:
- II. The Determinism Boundary Is Architectural, Not Advisory — reworded to name
  `discovery/` as the sole package permitted to import an LLM provider SDK, list the
  current concrete providers illustratively (not exhaustively), and state explicitly
  that the "no import path" rule holds "regardless of how many concrete providers
  exist." Intent unchanged.

Added principles: none

Added sections: none

Removed sections: none

Modified sections:
- Development Workflow & Quality Gates — the Principle II boundary-test bullet reworded
  from "an LLM client" to "any LLM provider SDK" for consistency with the reworded
  principle; no behavioral change, since that bullet was already provider-generic.

Templates requiring updates:
- ✅ .specify/templates/plan-template.md, spec-template.md, tasks-template.md — checked
  for literal `google.genai` references; none found (all already provider-generic where
  they discuss the determinism boundary). No changes needed.
- ⚠ .specify/templates/commands/*.md — directory does not exist in this project; skipped
- ⚠ README.md, docs/requirements-traceability.md, and this feature's plan.md/research.md
  do name `google.genai` concretely and accurately describe the system as it exists
  today (the Groq fallback is not yet implemented). Deliberately NOT updated by this
  amendment — updating them now would document a provider that doesn't exist in the code
  yet, which is exactly the kind of undocumented-drift Principle X forbids in the other
  direction. These are the responsibility of the `/speckit-plan` and `/speckit-implement`
  steps that actually build the fallback, not this constitution amendment.

Follow-up TODOs: none.
-->

# Computer-Use Automation System Constitution

## Core Principles

### I. Typed Contracts at Every Boundary

Every module boundary MUST exchange explicit Pydantic v2 models or Protocols — never
raw dicts, never positional tuples. Observations, actions, locators, artifacts, replay
results, escalation requests, and policy decisions are all declared types with no
untyped escape hatches. `mypy` MUST run in strict mode and MUST pass before any change
merges.

**Rationale**: In a regulated financial system, the boundary between "the model
proposed this" and "the system executed this" is the safety boundary. Untyped data
crossing that boundary makes it impossible to statically prove what can and cannot
happen at replay time.

### II. The Determinism Boundary Is Architectural, Not Advisory

`discovery/` is the only package permitted to import an LLM provider SDK — currently
`google.genai` (Gemini) and the Groq/OpenAI-compatible client used for a fallback
provider, and any provider added after either of those. The replay execution path MUST
have no import path to `discovery/` or to any LLM provider SDK, directly or
transitively, regardless of how many concrete providers exist. This is enforced two
ways: an automated test that fails the build if the determinism boundary is violated
(a static import-graph check against the full list of forbidden provider-SDK module
prefixes, not one hardcoded name), and a runtime assertion that zero model calls occur
during a replay.

**Rationale**: "No model in the decision loop during replay" is the core product claim.
A code review promise is not sufficient for a regulated back-office system — the
guarantee must be mechanically checked on every build, not remembered by every
contributor. Naming the current providers illustratively (rather than encoding "no
`google.genai`" as if that were the whole rule) is what keeps the boundary test correct
as providers are added or swapped, instead of silently under-enforcing the moment a
second provider SDK exists.

### III. Seam-First Design

Perception and actuation on a UI surface MUST sit behind one narrow interface. The
recorded flow MUST never encode assumptions about the underlying surface technology
(browser DOM, accessibility tree, screenshot coordinates, desktop automation API).
Any component that is deliberately stubbed — the operator console, a desktop surface —
is stubbed at a real, typed seam with a working in-repo implementation behind it, never
as a TODO or a bare `pass`.

**Rationale**: The real environment is heterogeneous (modern web, legacy web, native
desktop) and multi-tenant at scale. A seam that leaks surface-specific assumptions into
the recorded flow cannot generalize across tenants running the same vendor product
differently configured, and cannot be extended to new surfaces without rewriting
recordings.

### IV. One Choke Point Per Cross-Cutting Concern

All actions MUST pass through a single policy authorization function shared by both the
discovery loop and the replay executor. All data written to logs, artifacts, or
evidence MUST pass through a single redaction function. Duplicating either concern
(a second authorization check, a second redaction path) is a defect, not a convenience.

**Rationale**: Safety guardrails and data protection are only as strong as their
weakest duplicate. A second, slightly-different policy check or redaction routine is
how allowlist bypasses and PII leaks actually happen in practice.

### V. Secrets and Regulated Data Never Land at Rest

Credentials, tokens, and full PII MUST NOT be persisted to artifacts, logs, evidence,
or the repository. Artifacts reference secrets symbolically and resolve them at
execution time from the environment. Redaction is applied before write, never as a
cleanup pass afterward.

**Rationale**: This system operates on regulated financial data at banks and credit
unions. Redact-before-write is the only pattern that has no window where sensitive data
briefly exists on disk; a "redact later" cleanup pass is a compliance liability by
construction.

### VI. Failures Are Classified, Never Conflated

Every outcome MUST resolve to exactly one of: an expected business outcome the caller
needs to know about, a recoverable condition handled by a bounded policy, or a hard
failure that stops and reports what step ran, what was expected, and what was observed.
Bare exceptions escaping a public entry point are defects. No silent retries, no blind
proceeding after an unverified action.

**Rationale**: A replay that can't distinguish "record not found" (expected outcome)
from "the app is broken" (hard failure) from "session timed out, safe to re-auth and
continue" (recoverable) is not production-usable in back-office workflows where these
three cases require entirely different responses from the calling agent.

### VII. Test-Driven, With Tests Where They Count

The failing test MUST be written before the implementation for: the artifact schema,
the locator resolution ladder, the policy engine, the redactor, the outcome/recovery
classifier, and the control-transfer state machine. These are load-bearing and MUST be
testable against the mock surface with no network or model access.

**Rationale**: These six components are the ones where a silent regression causes
either a safety violation (policy, redaction) or a false "success" report (artifact
schema, locator ladder, classifier, state machine). Everything else in the system can
be developed pragmatically; these cannot.

### VIII. Every Run Produces Evidence

Discovery runs, replay runs, and escalations MUST emit a structured, machine-readable
log of what was done and why, plus a richer signal (screenshot and observation
snapshot) at every failure and escalation point.

**Rationale**: When a human is escalated to or a replay fails, the evidence captured at
that moment is the only way to diagnose what happened without re-running against a live
(and possibly now-changed) system state.

### IX. Appropriate Simplicity Is a Hard Requirement

Add no database, queue, worker pool, vector store, message broker, orchestration
framework, or service boundary unless a requirement cannot be met without it. Prefer
the filesystem and a single process. Minimize dependencies; every dependency added must
be justifiable in one sentence. Designing abstractions so they *could* scale is
valuable; building scaling infrastructure now is not.

**Rationale**: The brief explicitly does not reward feature breadth, framework
name-dropping, or scaling infrastructure. Multi-tenant and desktop support are designed
for, not built. Infrastructure that isn't load-bearing for a requirement is a defect,
not a feature.

### X. Every Decision Must Be Defensible and Every Cut Must Be Declared

Non-obvious trade-offs are recorded in the design write-up at the time they are made,
not retroactively. Anything deliberately mocked, stubbed, or descoped is documented
with the reason and what would replace it. Undocumented scope reduction is a defect.

**Rationale**: This mirrors the project's own ground-truth discipline (see
`docs/requirements-traceability.md` and `/REPORT.md` in `CLAUDE.md`): a requirement that
is thinned without a recorded reason is indistinguishable, later, from a requirement
that was simply missed.

### XI. Ground Truth Is the Assignment Brief, Not the Spec

The authoritative requirements for this repository are `docs/assignment.pdf`, extracted
verbatim to `docs/assignment.md`, and indexed with stable IDs in
`docs/requirements-traceability.md`. These three files are read-only inputs and are
never edited to match the implementation. Specs, plans, tasks, and code are derivative
artifacts and MUST trace to at least one requirement ID in that traceability table.
Where a derived document (spec, plan, tasks, or code comment) conflicts with the brief,
the brief wins and the derived document is corrected — not the other way around. Every
phase gate re-reads the traceability table before proceeding, and no phase is complete
while a row it claimed is unevidenced.

**Rationale**: A specification is someone's interpretation of the brief, produced under
time pressure and subject to drift as clarifications and implementation decisions
accumulate. If the spec were treated as ground truth, an early misreading of the brief
would silently become permanent and unfalsifiable. Keeping the brief itself — not any
derived document — as the single point of authority is what makes "does this
implementation actually satisfy the assignment" a checkable question at any point in the
project, not just a matter of internal consistency between spec and code.

## Technology & Architecture Constraints

- **Language/runtime**: Python 3.11+, no exceptions.
- **Typing**: Pydantic v2 models and `typing.Protocol` at every module boundary
  (Principle I); `mypy --strict` is a required, non-bypassable gate.
- **Process model**: single process, filesystem-backed artifacts and evidence
  (Principle IX). No database, queue, or broker unless a specific requirement in
  `docs/requirements-traceability.md` cannot be satisfied without one — and if one is
  ever introduced, the justification is recorded in `/REPORT.md` under a decision entry,
  not just in a commit message.
- **Determinism boundary**: enforced by an automated import-graph test plus a runtime
  zero-model-calls assertion during replay (Principle II). This test is part of the
  standard test suite, not an optional/manual check.
- **Surface abstraction**: one narrow Protocol for perception + actuation; recorded
  flows are surface-agnostic (Principle III).

## Development Workflow & Quality Gates

- Every module boundary change is reviewed against Principle I (typed contracts) and
  must pass `mypy --strict` before merge.
- Any change touching the replay executor, discovery loop, policy engine, or redactor
  MUST include or update the corresponding load-bearing test from Principle VII before
  the implementation change is accepted.
- Any change that could plausibly create an import path from the replay executor to
  `discovery/` or to any LLM provider SDK MUST be caught by the Principle II boundary
  test; a red boundary test blocks merge unconditionally.
- Every new requirement worked on MUST map to at least one requirement ID in
  `docs/requirements-traceability.md` (Principle XI); the Status column and
  "Where satisfied" evidence are updated as part of the same change, not after.
- Any deliberate thinning, stub, or scope cut is recorded in `/REPORT.md` under `Cuts`
  at the time the decision is made (Principle X), cross-referenced from the relevant
  traceability row.

## Governance

Authority in this repository is strictly ordered, highest first: `docs/assignment.pdf`
(and its verbatim extraction `docs/assignment.md`, indexed by
`docs/requirements-traceability.md`) outranks this constitution, which outranks
`CLAUDE.md`, which outranks any spec, plan, or tasks document. This constitution
supersedes all other engineering practices and prior informal agreements for this
repository, but it is itself subordinate to the brief per Principle XI: where anything
in this constitution were ever found to conflict with the brief, the brief governs and
this constitution is amended to match, not the reverse. `CLAUDE.md` and
`docs/requirements-traceability.md` impose additional process constraints (e.g., mapping
work to requirement IDs, never editing the ground-truth docs); those constraints apply
in addition to this constitution, and in the event of conflict the stricter requirement
governs — except where the conflict is with the brief itself, in which case the brief
always wins regardless of which document is "stricter."

**Amendment procedure**: Amendments are proposed as a change to this file. Every
amendment MUST include an updated Sync Impact Report (prepended as an HTML comment) and
MUST re-validate the Consistency Propagation Checklist against
`.specify/templates/plan-template.md`, `.specify/templates/spec-template.md`,
`.specify/templates/tasks-template.md`, any `.specify/templates/commands/*.md`, and
runtime guidance docs (`CLAUDE.md`, `README.md` if present). An amendment is not
complete until that propagation is done or explicitly deferred with a recorded TODO.

**Versioning policy** (semantic versioning applied to governance, not code):
- **MAJOR**: backward-incompatible principle removal or redefinition (e.g., dropping
  the determinism boundary requirement, or weakening it from "architectural" to
  "advisory").
- **MINOR**: a new principle or section added, or materially expanded guidance on an
  existing principle.
- **PATCH**: clarifications, wording fixes, typo corrections, non-semantic refinements.

**Compliance review**: Every plan produced by `/speckit-plan` MUST pass a Constitution
Check gate against these principles before Phase 0 research and be re-checked after
Phase 1 design. Any violation must be justified in that plan's Complexity Tracking
table — an unjustified violation blocks the plan. Reviewers treat this constitution as
higher authority than convenience, precedent, or reviewer preference.

**Version**: 1.2.0 | **Ratified**: 2026-08-22 | **Last Amended**: 2026-08-23
