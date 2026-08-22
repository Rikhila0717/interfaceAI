# Requirements Traceability

Source of truth: `docs/assignment.pdf` (verbatim text: `docs/assignment.md`).
Every requirement below is quoted or tightly paraphrased from Section 3, 4 and 6 of the brief.
No row may be dropped, merged away, or marked done without evidence. If a row is
deliberately thinned, it must be recorded under `Cuts` in `/REPORT.md`.

## Must-have capabilities (Section 3)

| ID | Requirement | Status | Where satisfied |
|----|-------------|--------|-----------------|
| R1.1 | Accept a goal + a target (app/URL/entry point) as input | ☐ | |
| R1.2 | LLM-driven observe → decide → act loop against a live surface | ☐ | |
| R1.3 | Stopping conditions: max steps, timeout, dead-end | ☐ | |
| R1.4 | Agent actually interacts with a real UI (click, type, navigate, read state) | ☐ | Mechanism implemented and smoke-tested against live Chromium: `src/cua/surface/playwright_adapter.py`. Agent-driven exercise via a real goal pending US1. |
| R1.5 | Mechanism biased toward surfaces with NO clean DOM | ☐ | `src/cua/surface/playwright_adapter.py` (accessibility-role-based `observe()`); verified against deliberately hostile markup in `src/cua/mock_target/`. |
| R2.1 | Typed, serializable artifact emitted after a successful run | ☐ | Schema + filesystem/YAML store implemented and round-trip tested: `src/cua/artifact/models.py`, `src/cua/artifact/store.py`, `tests/unit/test_artifact_schema.py`. Emission by a real discovery run pending US1. |
| R2.2 | Artifact expresses ordered steps / actions | ☐ | `CapabilitySpec.steps: list[StepSpec]` in `src/cua/artifact/models.py`. |
| R2.3 | Artifact expresses how each target element is identified + robustness reasoning | ☐ | `TargetDescriptor`/`TargetSignal` (min 2 ranked signals) in `src/cua/surface/protocol.py`. |
| R2.4 | Artifact expresses typed input parameters | ☐ | `InputParamSpec` in `src/cua/artifact/models.py`. |
| R2.5 | Artifact expresses typed outputs / data to extract and their shape | ☐ | `OutputFieldSpec` in `src/cua/artifact/models.py`. |
| R2.6 | Artifact expresses a checkpoint / success condition | ☐ | `Checkpoint`/`CheckpointCondition` in `src/cua/artifact/models.py`. |
| R2.7 | Artifact is versioned and reviewable by both a human and a calling agent | ☐ | `CapabilitySpec.version`, `review_state`, `content_hash`; JSON Schema export at `src/cua/artifact/schema_export.py`. Human-facing `capabilities show`/`approve` CLI commands pending US1. |
| R2.8 | Artifact is decoupled from the raw model transcript | ☐ | Schema shape supports this (`src/cua/artifact/models.py`); actual distillation pending `discovery/distill.py` (US1). |
| R3.1 | Replay from artifact + params with NO LLM in the decision loop | ☐ | Determinism boundary under continuous test: `tests/boundary/test_determinism_boundary.py` (verified to actually catch a forbidden import). `replay/` executor pending US2. |
| R3.2 | Replay uses stable element/control targeting | ☐ | |
| R3.3 | Replay verifies the checkpoint / success condition | ☐ | |
| R3.4 | Replay returns declared outputs to the caller | ☐ | |
| R3.5 | Result contract distinguishes EXPECTED BUSINESS OUTCOMES | ☐ | |
| R3.6 | Result contract distinguishes RECOVERABLE CONDITIONS | ☐ | |
| R3.7 | Result contract distinguishes HARD FAILURES | ☐ | |
| R3.8 | Failure detail states what step, what was expected, what was observed | ☐ | |
| R4.1 | Explicit, configurable allowlist: permitted domains/routes AND action types | ☐ | `authorize()` choke point implemented and unit-tested: `src/cua/policy/engine.py`, `src/cua/policy/models.py`, `tests/unit/test_policy_engine.py`. Realistic default config pending US3. |
| R4.2 | Agent must not act outside the allowlist | ☐ | Same as R4.1 — `authorize()` refuses by default (no matching allowlist entry). |
| R4.3 | Safe/reversible vs risky/irreversible distinction, risky handled conservatively | ☐ | `authorize()` carries a `risk_class` field now (`src/cua/policy/engine.py`); real classifier is `policy/risk.py` (US3). |
| R4.4 | Never persist secrets or raw sensitive data into artifacts or logs; redact | ☐ | `redact()` implemented, unit-tested, and wired into every write path from day one: `src/cua/evidence/redact.py`, `src/cua/evidence/logging.py`, `src/cua/evidence/writer.py`, `tests/unit/test_redactor.py`. |
| R5.1 | Structured log of what the agent did AND WHY | ☐ | structlog JSON Lines pipeline implemented and smoke-tested: `src/cua/evidence/logging.py`, `src/cua/evidence/writer.py`. Reasoning capture pending `discovery/loop.py` (US1). |
| R5.2 | At least one richer signal on failure (screenshot / DOM snapshot / trace) | ☐ | Screenshot + observation-snapshot writers implemented: `src/cua/evidence/writer.py`. |
| R6.1 | Detect a stuck/blocked state and raise an intervention request | ☐ | |
| R6.2 | Request carries context: capability/goal, current step, current state/screenshot, why it stopped | ☐ | |
| R6.3 | Human operates the SAME live session, not a fresh one | ☐ | |
| R6.4 | Control is handed back so the run can resume or complete | ☐ | |
| R6.5 | Context and evidence preserved across the handoff | ☐ | |
| R6.6 | What the human did is recorded | ☐ | |
| R6.7 | It is knowable who is (or should be) in control | ☐ | |
| R7.1 | REPORT: surface abstraction — seam between perceive/act and the recorded flow | ☐ | REPORT.md §4; `src/cua/surface/protocol.py` (`SurfaceAdapter` Protocol) + `src/cua/surface/desktop_adapter.py` (second adapter proves the seam holds). |
| R7.2 | REPORT: multi-tenant reuse / safe specialization, and drift detection | ☐ | REPORT.md §4 |

## Non-negotiable (Section 4)

| ID | Requirement | Status | Where satisfied |
|----|-------------|--------|-----------------|
| N1 | At least one GENUINE LLM-driven run against a live surface, evidence in /evidence/ | ☐ | Evidence-writing infrastructure ready: `src/cua/evidence/writer.py`. The genuine run itself is US1 + Polish (T066). |
| N2 | No real credentials, no real PII, no ToS-violating target | ☐ | `src/cua/mock_target/data.py` (synthetic fixture only); `.env.example`/`src/cua/config/settings.py` (secrets never committed). |
| N3 | Everything mocked or stubbed is deliberate and documented | ☐ | `src/cua/surface/desktop_adapter.py` (documented stub, not a bare TODO). |

## Deliverables (Section 6) — exact paths and headings

| ID | Requirement | Status | Where satisfied |
|----|-------------|--------|-----------------|
| D1 | `/README.md`: setup + run, keys/config, how to run without live services | ☐ | |
| D2 | `/README.md`: demo path — exact commands to run agent on a goal, then replay | ☐ | |
| D3 | `/REPORT.md` ~1-3 pages, seven headings VERBATIM: Architecture; Artifact schema; Determinism & error handling; Heterogeneity & multi-tenant; Escalation & handoff; Safety; Cuts | ☐ | |
| D4 | `/evidence/`: saved example artifact | ☐ | |
| D5 | `/evidence/`: logs from a discovery run | ☐ | |
| D6 | `/evidence/`: logs from a replay run | ☐ | |
| D7 | `/evidence/`: one replay hitting an error or exceptional state | ☐ | |
| D8 | Public git repository | ☐ | |

## Explicit anti-goals (Section 7)

- Feature breadth is NOT rewarded.
- Framework name-dropping is NOT rewarded.
- Building scaling infrastructure (queues, clusters, multi-tenant plumbing) is NOT rewarded.
- Multi-tenant support and desktop support are NOT to be implemented — only designed for.
- "A small, correct, well-argued system is the goal."
- Stretch goals (Section 8): at most one or two, and only with a solid core.
