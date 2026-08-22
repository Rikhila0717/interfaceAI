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
| R1.4 | Agent actually interacts with a real UI (click, type, navigate, read state) | ☐ | |
| R1.5 | Mechanism biased toward surfaces with NO clean DOM | ☐ | |
| R2.1 | Typed, serializable artifact emitted after a successful run | ☐ | |
| R2.2 | Artifact expresses ordered steps / actions | ☐ | |
| R2.3 | Artifact expresses how each target element is identified + robustness reasoning | ☐ | |
| R2.4 | Artifact expresses typed input parameters | ☐ | |
| R2.5 | Artifact expresses typed outputs / data to extract and their shape | ☐ | |
| R2.6 | Artifact expresses a checkpoint / success condition | ☐ | |
| R2.7 | Artifact is versioned and reviewable by both a human and a calling agent | ☐ | |
| R2.8 | Artifact is decoupled from the raw model transcript | ☐ | |
| R3.1 | Replay from artifact + params with NO LLM in the decision loop | ☐ | |
| R3.2 | Replay uses stable element/control targeting | ☐ | |
| R3.3 | Replay verifies the checkpoint / success condition | ☐ | |
| R3.4 | Replay returns declared outputs to the caller | ☐ | |
| R3.5 | Result contract distinguishes EXPECTED BUSINESS OUTCOMES | ☐ | |
| R3.6 | Result contract distinguishes RECOVERABLE CONDITIONS | ☐ | |
| R3.7 | Result contract distinguishes HARD FAILURES | ☐ | |
| R3.8 | Failure detail states what step, what was expected, what was observed | ☐ | |
| R4.1 | Explicit, configurable allowlist: permitted domains/routes AND action types | ☐ | |
| R4.2 | Agent must not act outside the allowlist | ☐ | |
| R4.3 | Safe/reversible vs risky/irreversible distinction, risky handled conservatively | ☐ | |
| R4.4 | Never persist secrets or raw sensitive data into artifacts or logs; redact | ☐ | |
| R5.1 | Structured log of what the agent did AND WHY | ☐ | |
| R5.2 | At least one richer signal on failure (screenshot / DOM snapshot / trace) | ☐ | |
| R6.1 | Detect a stuck/blocked state and raise an intervention request | ☐ | |
| R6.2 | Request carries context: capability/goal, current step, current state/screenshot, why it stopped | ☐ | |
| R6.3 | Human operates the SAME live session, not a fresh one | ☐ | |
| R6.4 | Control is handed back so the run can resume or complete | ☐ | |
| R6.5 | Context and evidence preserved across the handoff | ☐ | |
| R6.6 | What the human did is recorded | ☐ | |
| R6.7 | It is knowable who is (or should be) in control | ☐ | |
| R7.1 | REPORT: surface abstraction — seam between perceive/act and the recorded flow | ☐ | REPORT.md §4 |
| R7.2 | REPORT: multi-tenant reuse / safe specialization, and drift detection | ☐ | REPORT.md §4 |

## Non-negotiable (Section 4)

| ID | Requirement | Status |
|----|-------------|--------|
| N1 | At least one GENUINE LLM-driven run against a live surface, evidence in /evidence/ | ☐ |
| N2 | No real credentials, no real PII, no ToS-violating target | ☐ |
| N3 | Everything mocked or stubbed is deliberate and documented | ☐ |

## Deliverables (Section 6) — exact paths and headings

| ID | Requirement | Status |
|----|-------------|--------|
| D1 | `/README.md`: setup + run, keys/config, how to run without live services | ☐ |
| D2 | `/README.md`: demo path — exact commands to run agent on a goal, then replay | ☐ |
| D3 | `/REPORT.md` ~1-3 pages, seven headings VERBATIM: Architecture; Artifact schema; Determinism & error handling; Heterogeneity & multi-tenant; Escalation & handoff; Safety; Cuts | ☐ |
| D4 | `/evidence/`: saved example artifact | ☐ |
| D5 | `/evidence/`: logs from a discovery run | ☐ |
| D6 | `/evidence/`: logs from a replay run | ☐ |
| D7 | `/evidence/`: one replay hitting an error or exceptional state | ☐ |
| D8 | Public git repository | ☐ |

## Explicit anti-goals (Section 7)

- Feature breadth is NOT rewarded.
- Framework name-dropping is NOT rewarded.
- Building scaling infrastructure (queues, clusters, multi-tenant plumbing) is NOT rewarded.
- Multi-tenant support and desktop support are NOT to be implemented — only designed for.
- "A small, correct, well-argued system is the goal."
- Stretch goals (Section 8): at most one or two, and only with a solid core.
