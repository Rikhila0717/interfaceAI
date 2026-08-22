# Operator Console HTTP Contract

Minimal FastAPI + Jinja2 + HTMX(-from-CDN) app. Serves the human side of escalation and
control handoff (spec User Story 4, FR-034, FR-036–FR-041) plus the artifact approval action
(FR-048). Not a general admin UI — exactly the surfaces the spec requires and no more
(Constitution IX). [R6.1–R6.7, R2.7]

## `GET /interventions` [R6.1]

List currently open `InterventionRequest`s (polled by HTMX every few seconds — this is the
"minimal but genuinely working" polling mechanism, not a websocket/co-browsing channel).

## `GET /interventions/{run_id}` [R6.2]

Renders one intervention's full context (FR-035): capability/goal, current step, current
screen state, screenshot. Links to the live Playwright session's window on the operator's own
machine (Playwright runs headed — the human interacts with the actual browser window, not a
proxied view; the console coordinates the *lease*, it does not proxy pixels, per the plan
input's explicit design). [R6.3]

Buttons: **Resume**, **Abort**, **Fail** (FR-041), each requiring a note field (FR-040).
[R6.6]

## `POST /interventions/{run_id}/resume` [R6.4]

Body: `{ note: str }`.

1. Validates the caller currently holds no conflicting lease. [R6.7]
2. Transfers `ControlLease.holder` from `human` back to `agent`. [R6.4, R6.7]
3. Records `human_note` and a post-handoff `Observation` (compared against the pre-handoff one
   for the before/after evidence — FR-040). [R6.5, R6.6]
4. Signals the paused run to re-observe and re-verify its checkpoint before continuing
   (FR-038/FR-039) — the run process itself performs the re-observation; this endpoint only
   flips the lease and appends evidence. [R6.4]

## `POST /interventions/{run_id}/abort` [R6.4]

Body: `{ note: str }`. Ends the run with a recorded `stop_reason` of `human_aborted`; releases
the lease; no further automated action is taken (FR-041).

## `POST /interventions/{run_id}/fail` [R6.4]

Body: `{ note: str }`. Ends the run reporting a hard failure with the human's note attached as
context (FR-041) — distinct from `abort` in that `fail` explicitly marks the run's outcome as a
failure for the caller, where `abort` is a neutral stop.

## `GET /capabilities/{name}/versions/{version}/approve` [R2.7]

Renders the approval confirmation page — full artifact contents plus any risky/irreversible
step flagged (FR-048).

## `POST /capabilities/{name}/versions/{version}/approve` [R2.7, R4.3]

Body: `{ note: str }`. The explicit human action that moves `review_state: draft → approved`.
This is the *only* code path that can set `review_state: approved` (FR-048) — there is no
programmatic/automatic approval path anywhere else in the system.

## Enforcement note

Every one of these POST handlers calls the same `authorize()`/lease-transfer logic used by the
CLI and the discovery/replay executors — the console is a thin HTTP front end over `control/`
and `artifact/store.py`, not a second implementation of control-transfer or approval semantics
(Constitution IV: one choke point, never duplicated).
