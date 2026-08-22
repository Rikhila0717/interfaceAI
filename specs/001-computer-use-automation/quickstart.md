# Quickstart: Validate the Computer-Use Automation System End to End

This is a runnable validation guide, not implementation documentation — see `data-model.md`
and `contracts/` for the shapes referenced below. Commands assume the CLI contract in
`contracts/cli.md`.

## Prerequisites

- Python 3.11+, `uv` installed.
- `ANTHROPIC_API_KEY` set in the environment (copy `.env.example` to `.env` and fill it in) —
  required only for `cua discover`; every other command runs with no network and no model
  access (Constitution II).
- `uv sync` then `uv run playwright install chromium` (one-time browser download).

## 1. Run without any live/external service

Everything except the discovery LLM call runs fully local and offline:

```bash
uv run cua serve-mock --institution variant-a --port 8000 &
uv run cua serve-console --port 8100 &
```

Both are local FastAPI processes serving synthetic in-memory data — no external network calls,
no real credentials (spec FR-047).

## 2. Genuine LLM-driven discovery (spec SC-001, N1)

```bash
uv run cua discover \
  --goal "look up member 12345 and read their current savings balance" \
  --target-url http://localhost:8000/ \
  --name lookup-member-balance
```

Expected: the headed Chromium window actually navigates the mock console; stdout reports
`stop_reason: goal_reached` and prints the new draft artifact's path
(`capabilities/lookup-member-balance/v1.yaml`). Evidence (structured log, per-step screenshots
and observation snapshots) lands under `evidence/runs/<run_id>/`.

## 3. Review and approve the artifact

```bash
uv run cua capabilities show lookup-member-balance --version 1
uv run cua capabilities approve lookup-member-balance --version 1 --note "reviewed, looks correct"
```

Expected: `review_state` flips from `draft` to `approved` — the *only* way this happens
(spec FR-048).

## 4. Deterministic replay, no LLM (spec SC-002)

```bash
uv run cua replay lookup-member-balance --param member_id=12345
```

Expected: exit code 0, `status: success`, `outputs.savings_balance` populated. Confirm with
`ANTHROPIC_API_KEY` unset in a second shell that this still works — that's the determinism
boundary made observable (Constitution II), not just asserted.

## 5. Exceptional-state replay (spec SC-003, D7)

```bash
uv run cua replay lookup-member-balance --param member_id=99999   # triggers no_such_member naturally
uv run cua serve-mock --institution variant-a --port 8000 --fault validation_error &   # separate faulted session for the sub-account flow
```

Expected: the no-such-member case returns `status: business_outcome`, `code: MEMBER_NOT_FOUND`
— not an error/crash. Repeat against each of the six injected faults (`contracts/mock-target-app.md`)
against whichever capability exercises that fault, and confirm each resolves to exactly one of
`success` / `business_outcome` / `hard_failure`, never an unclassified exception.

## 6. Human escalation and handoff (spec SC-004, User Story 4)

```bash
uv run cua serve-mock --institution variant-a --port 8000 --fault unexpected_dialog &
uv run cua replay lookup-member-balance --param member_id=12345
```

Expected: the replay pauses, an `InterventionRequest` appears at `http://localhost:8100/interventions`,
showing goal/step/screenshot/reason. Manually dismiss the dialog in the same headed browser
window, click **Resume** with a note. Expected: the run re-observes, re-verifies its checkpoint,
and either completes or reports its next real outcome — never blindly continues.

## 7. Cross-institution reuse via override (spec SC-007, User Story 5)

```bash
uv run cua serve-mock --institution variant-b --port 8001 &
uv run cua replay lookup-member-balance --institution variant-b --param member_id=12345
```

Expected: succeeds against the differently-branded `variant-b` console using
`capabilities/lookup-member-balance/overrides/variant-b.yaml`, with zero changes to
`v1.yaml` itself.

## 8. Inspect evidence

```bash
uv run cua evidence show <run-id>
```

Confirms the structured JSON Lines log, screenshots, and observation snapshots exist and
contain zero unredacted secrets/PII (spec SC-006) — spot-check by grepping the run directory
for the raw `member_id` value used and confirming any *marked-secret* field never appears
(member IDs here are not secret; this check matters once a capability declares a `secret: true`
parameter, e.g., a password field in a future capability).

## Demo path for `/README.md`

Steps 1–4 above are the minimum "exact commands" demo path required by spec deliverable D2:
serve the mock app, run one real discovery goal, review + approve, then replay it with no LLM
involved.
