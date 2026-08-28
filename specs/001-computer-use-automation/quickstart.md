# Quickstart: Validate the Computer-Use Automation System End to End

This is a runnable validation guide, not implementation documentation — see `data-model.md`
and `contracts/` for the shapes referenced below. Commands assume the CLI contract in
`contracts/cli.md`.

## Prerequisites

- Python 3.11+, `uv` installed.
- `GEMINI_API_KEY` set in the environment (copy `.env.example` to `.env` and fill it in) —
  required only for `cua discover`; every other command runs with no network and no model
  access (Constitution II).
- `GROQ_API_KEY` (optional): enables an automatic fallback to Groq
  (`openai/gpt-oss-120b`) if Gemini becomes unavailable mid-run —
  operational resilience, maps to no requirement ID, see research.md "LLM provider fallback".
  Every step below works identically with or without it set.
- `uv sync` then `uv run playwright install chromium` (one-time browser download).

## 1. Run without any live/external service

Everything except the discovery LLM call runs fully local and offline:

```bash
uv run cua serve-mock --institution variant_a --port 8000 &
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
`GEMINI_API_KEY` unset in a second shell that this still works — that's the determinism
boundary made observable (Constitution II), not just asserted.

## 5. Exceptional-state replay (spec SC-003, D7)

`lookup-member-balance`'s recorded step always types the literal `"12345"` — it declares no
`input_parameters`, so `--param member_id=...` has no placeholder to substitute into and is a
no-op for this artifact (a discovered flow records literal typed values unless an operator
explicitly parameterizes it at distill time; see `/REPORT.md` Safety). To see an exceptional
state with this artifact, use `--fault` on the mock server instead — `no_such_member` makes
the declared `savings_balance` output genuinely unresolvable regardless of which ID was
searched:

```bash
uv run cua serve-mock --institution variant_a --port 8000 --fault no_such_member &
uv run cua replay lookup-member-balance
```

Expected: since this artifact declares no `known_outcomes`, the mismatch is unclassified and
the run raises a real `InterventionRequest` rather than silently mis-reporting success — see
step 6 for resolving it via the operator console (this is exactly what
`evidence/runs/replay-e9c02bee/` shows). All six injected faults
(`contracts/mock-target-app.md`) and the `success`/`business_outcome`/`hard_failure`
classification they resolve to (using hand-authored specs that *do* declare matching
`known_outcomes`) are exercised without a model or a human in the loop by
`tests/integration/test_replay_faults.py` — run `uv run pytest tests/integration/test_replay_faults.py -v`
to see all of them pass against the real, live mock console.

## 6. Human escalation and handoff (spec SC-004, User Story 4)

`unexpected_dialog` only fires on the sub-account confirmation page, which
`lookup-member-balance` never visits — Playwright auto-dismisses that dialog silently anyway
(see `/REPORT.md`), so it isn't a real trigger for this capability. `no_such_member` is: with
that fault active, `lookup-member-balance`'s declared `savings_balance` output genuinely
cannot be found on screen, which is exactly the "no matching outcome, no matching recovery
policy" condition that raises a real `InterventionRequest` — live-verified this way
(`evidence/runs/replay-e9c02bee/`).

```bash
uv run cua serve-mock --institution variant_a --port 8000 --fault no_such_member &
uv run cua serve-console --port 8100 &
uv run cua replay lookup-member-balance --param member_id=12345
```

Expected: the replay pauses, an `InterventionRequest` appears at `http://localhost:8100/interventions`,
showing goal/step/screenshot/reason. Inspect it, then resolve it — **Resume** with a note if
you've changed something that would make the output resolvable now (the run re-observes,
re-verifies, and retries — never blindly continuing), or **Fail**/**Abort** with a note
otherwise, exactly as `evidence/runs/replay-e9c02bee/` shows.

## 7. Cross-institution reuse via override (spec SC-007, User Story 5)

`InstitutionOverride` patches `TargetSignal` lists, business-outcome detections, per-step
checkpoint conditions, and the overall success condition (never a step's literal
`NavigateAction.url`), so this only works when both institutions serve the same routes on the
same host:port — the realistic case for two branded configurations of the same vendor
product. Stop the `variant_a` server from step 1 first, then:

```bash
uv run cua serve-mock --institution variant_b --port 8000 &
uv run cua replay lookup-member-balance --institution variant_b --param member_id=12345
```

Expected: succeeds against the differently-branded `variant_b` console using
`capabilities/lookup-member-balance/overrides/variant_b.yaml` (confirmed live: exit 0,
`savings_balance: 4,231.09`, one `DriftWarning` on the relabeled "Find Member" button), with
zero changes to the base capability artifact itself — `variant_b` renders the member-detail
page as two separate cells (`Member Name:` / `Member Number:`) instead of `variant_a`'s single
`Member: <name> (ID <id>)` cell (FR-046), which is exactly what the override's
`checkpoint_overrides`/`success_condition_override` patch (see `data-model.md`,
`/REPORT.md` Heterogeneity & multi-tenant).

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
