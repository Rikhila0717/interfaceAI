# Mock Target Application Contract

The surface being automated (spec FR-043–FR-047), not part of the automation system's own API
surface — documented here because discovery/replay code is written against its behavior.
[R1.5, N2]

## Routes (per institution variant — `variant-a` and `variant-b` share routes, differ in
templates/labels/layout per FR-046) [R7.2]

- `GET /` — search page. Table-based layout, a top frameset with a nested content iframe,
  inline `onclick` handlers for the search button, no `data-testid` anywhere, form field names
  reused/duplicated across the frameset intentionally (FR-044).
- `POST /search` — accepts `member_id`; on success redirects into the framed member-detail view;
  on no match, renders the "no such member" state (FR-045).
- `GET /members/{member_id}` — member detail page (inside the content iframe), shows account
  balances in a nested `<table>`.
- `GET /members/{member_id}/new-sub-account` — multi-field sub-account form.
- `POST /members/{member_id}/new-sub-account` — validates fields server-side; on validation
  failure re-renders the form with inline (non-ARIA-labelled, legacy-style) error text; on
  success renders the confirmation screen.

## Fault injection

Session-scoped toggle, settable two ways (both specified in the plan input):

- Query parameter: `?fault=<name>` on any request sets the fault for that session going
  forward, persisted in a server-side session store (in-memory dict keyed by a session cookie
  — not a database; this is test-fixture state, not artifact/evidence state).
- CLI flag: `cua serve-mock --fault <name>` sets the default for all new sessions at startup.

`<name>` is one of exactly the six required by FR-045: [R3.5, R3.6, R3.7]

| Fault name | Effect |
|---|---|
| `no_such_member` | `POST /search` always renders the not-found state |
| `validation_error` | `POST .../new-sub-account` always fails a specific field's server-side validation |
| `permission_denied` | Any protected route renders a permission-denial screen instead of its normal content |
| `expired_session` | Any route redirects to a login/expired-session page instead of its normal content |
| `slow_load` | Introduces an artificial delay (and, at a higher severity, a failed load) before rendering |
| `unexpected_dialog` | Injects an unrequested confirm()-style dialog/interstitial mid-flow with no corresponding recorded step |

`fault=none` (or omitting the parameter) restores normal behavior — this is the default so
User Story 1's initial discovery run is not accidentally run against a faulted session.

## No real data [N2]

Seed data (`mock_target/data.py`) is a small in-memory fixture of synthetic member records —
fabricated IDs, names, and balances, never sourced from real individuals or real institutions
(FR-047, spec Assumptions, Constitution V).
