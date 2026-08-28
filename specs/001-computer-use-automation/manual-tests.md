# Manual Test Scenarios

Three additional runnable end-to-end scenarios, in the same format as `quickstart.md`, for
manual exploratory testing beyond that guide's minimum demo path. Each is self-contained —
prerequisites, exact commands, and expected outcomes — and exercises something `quickstart.md`
itself does not: a second, more complex goal (multi-field form to confirmation), a different
fault type on an already-approved capability, and the beyond-assignment-scope Groq LLM
fallback. See `quickstart.md` for the baseline demo path and full command reference; see
`contracts/mock-target-app.md` for the fault list and `contracts/cli.md` for the full CLI
contract.

## Prerequisites

Same as `quickstart.md`: `uv sync`, `uv run playwright install chromium`, `.env` copied from
`.env.example` with `GEMINI_API_KEY` set. `GROQ_API_KEY` is required only for Scenario 3;
Scenarios 1–2 work with or without it set.

---

## Scenario 1: Open a new sub-account (multi-field form → confirmation)

The other flow named in the brief alongside member lookup — never exercised by any committed
discovery run so far. `GET/POST /members/{member_id}/new-sub-account` presents a 3-field form
(`accountType` select, `initialDeposit` text field, `nickname` text field) that either
re-renders with an inline validation error or renders a "Sub-Account Confirmed" screen.

### 1. Serve the mock console and operator console

```bash
uv run cua serve-mock --institution variant_a --port 8000 &
uv run cua serve-console --port 8100 &
```

### 2. Genuine LLM-driven discovery

```bash
uv run cua discover \
  --goal "open a new savings sub-account for member 12345 with an initial deposit of $100 and nickname 'Vacation Fund', and reach the confirmation screen" \
  --target-url http://localhost:8000/ \
  --name open-sub-account
```

Expected: the headed browser navigates search → member detail → the sub-account form → fills
`accountType=savings`, `initialDeposit=100`, `nickname=Vacation Fund` → submits → confirms
`stop_reason: goal_reached` once "Sub-Account Confirmed" is on screen. This goal has more
steps than `lookup-member-balance` (search, open the sub-account link, fill three fields,
submit, verify) — expect more decisions and possibly more wall-clock time; the default
`--max-steps 40`/`--timeout-seconds 300` budgets are generous for a multi-step form. If the
model reports an unexpected stop (e.g. `dead_end` or `policy_refused`), that's a legitimate
result worth inspecting via `cua evidence show <run-id>` — discovery is exploratory, not
scripted.

### 3. Review and approve

```bash
uv run cua capabilities show open-sub-account --version 1
uv run cua capabilities approve open-sub-account --version 1 --note "reviewed, fields and confirmation check look correct"
```

If the recorded flow includes the risky/irreversible sub-account-creation step
(`policy/risk.py` classifies committing actions like "Submit" conservatively) and it was not
interactively confirmed during discovery (unattended run), `approve` will refuse without
`--force-unattended-risk-acknowledged` — this is FR-048's safety gate working as intended, not
a bug; either re-run discovery answering the confirmation prompt, or pass the flag deliberately.

### 4. Deterministic replay, no LLM

```bash
uv run cua replay open-sub-account --param member_id=12345
```

Expected: exit code 0, `status: success`. As with `lookup-member-balance`, the recorded step
types the literal values seen at discovery time unless the operator explicitly parameterized
them — `--param member_id=...` may be a no-op depending on what was declared as an
`input_parameter` vs. a fixed value (see `/REPORT.md` Safety, and `quickstart.md` step 5's
identical note).

### 5. Exceptional-state replay: `validation_error`

`validation_error` always fails the sub-account form's deposit-amount validation server-side
("Initial deposit must be at least $25.00"), regardless of the value actually submitted —
confirmed live: submitting `$100` (well above the stated minimum) still fails it, because the
fault forces the failure unconditionally, per `contracts/mock-target-app.md`.

```bash
uv run cua serve-mock --institution variant_a --port 8000 --fault validation_error &
uv run cua replay open-sub-account --param member_id=12345
```

Expected: since `open-sub-account` declares no `known_outcomes` for a validation failure (a
discovered flow only knows the happy path it was recorded on), the checkpoint after "submit"
never matches — the confirmation screen never appears — and this raises a genuine
`InterventionRequest` (`unrecoverable_condition`) rather than silently reporting success or a
generic crash.

### 6. Human escalation and handoff

```bash
uv run cua serve-mock --institution variant_a --port 8000 --fault validation_error &
uv run cua serve-console --port 8100 &
uv run cua replay open-sub-account --param member_id=12345
```

Expected: the replay pauses; `http://localhost:8100/interventions` lists it with
`reason: unrecoverable_condition`, the step index, and a screenshot of the still-showing form
with its inline error. Resolve with **Fail** and a note (nothing to fix — the fault is active
by design) to see the terminal `hard_failure` result recorded with your note; or clear the
fault and **Resume** to see the run re-observe and actually complete.

### 7. Inspect evidence

```bash
uv run cua evidence show <run-id>
```

---

## Scenario 2: A different fault, a different capability — `permission_denied`

`quickstart.md`'s own escalation demo (step 6) only ever exercises `no_such_member`. This
scenario reuses the already-approved `lookup-member-checking` capability (from earlier manual
testing — `capabilities/lookup-member-checking/v1.yaml`) against a fault that blocks the flow
by a completely different mechanism: the entire protected page is replaced by an access-denied
screen, so the checkpoint fails on a missing *target* (the member-ID textbox itself never
renders), not a missing *output*.

### 1. Baseline: confirm the capability still replays cleanly, unfaulted

```bash
uv run cua serve-mock --institution variant_a --port 8000 &
uv run cua replay lookup-member-checking --param member_id=67890
```

Expected: exit code 0, `status: success`, `outputs.checking_balance` populated (`$220.10` for
member 67890 in the shipped seed data) — confirmed live.

### 2. Restart the mock console with `permission_denied` as the default fault

```bash
uv run cua serve-mock --institution variant_a --port 8000 --fault permission_denied &
uv run cua serve-console --port 8100 &
uv run cua replay lookup-member-checking --param member_id=67890
```

Expected: the replay pauses almost immediately (step 1). At
`http://localhost:8100/interventions/<run-id>` the reason reads
`unrecoverable_condition — step 1: expected 'textbox element (e5)', observed 'no matching
element'` — confirmed live: the member-ID search box the recorded flow expects to type into
simply isn't on the access-denied page. This is a target-resolution failure, distinct in kind
from Scenario 1's output-checkpoint failure and `quickstart.md`'s not-found-output failure —
three different ways a mismatch gets detected, all correctly routed to the same escalation
path rather than three different failure modes.

### 3. Resolve it

Fail with a note (the denial is fault-injected and permanent for this session, nothing an
operator can fix by retrying):

```bash
curl -s -X POST http://localhost:8100/interventions/<run-id>/fail \
  --data-urlencode "note=permission_denied fault active by design — nothing to fix, failing the run"
```

or use the same form in a browser at the URL above. Expected `result.json`:
`{"status": "hard_failure", "failed_step_index": 1, "expected": "textbox element (e5)",
"observed": "no matching element", "error": "operator marked failed: ..."}` — confirmed live.

### 4. Inspect evidence

```bash
uv run cua evidence show <run-id>
```

Restart the mock server without `--fault` afterward to return to normal behavior for further
testing.

---

## Scenario 3: Groq LLM-provider fallback (beyond assignment scope)

Maps to no requirement ID — an operational-resilience addition (see `research.md` "LLM
provider fallback", `/REPORT.md` Cuts). Requires `GROQ_API_KEY` in `.env`. This forces the
fallback deterministically rather than waiting for a real Gemini outage/quota exhaustion, the
same way it was live-verified (`evidence/runs/discover-d702e013/`).

### 1. Serve the mock console

```bash
uv run cua serve-mock --institution variant_a --port 8000 &
uv run cua serve-console --port 8100 &
```

### 2. Force a genuine Gemini failure for one run only

`GEMINI_API_KEY` is overridden for this single command only (via `env`, not `.env` — your real
key is untouched):

```bash
env GEMINI_API_KEY="deliberately-invalid-key-to-force-fallback" uv run cua discover \
  --goal "look up member 12345 and read their current savings balance" \
  --target-url http://localhost:8000/ \
  --name groq-fallback-manual-test \
  --max-steps 15 \
  --timeout-seconds 120
```

Expected: stdout/stderr show a real `HTTP 400` from `generativelanguage.googleapis.com`
(invalid key — a genuine `google.genai.errors.ClientError`), immediately followed by real
`200 OK` responses from `api.groq.com` — confirmed live. `evidence/runs/<run-id>/log.jsonl`'s
`decision` events show `"provider": "groq", "model": "openai/gpt-oss-120b"` from the very
first step onward (sticky fallback: once Gemini fails once, the rest of the run stays on
Groq). Note observed live: `openai/gpt-oss-120b` sometimes doesn't call `finish_goal` promptly
after a `read` action even once it has the value — if the run pauses with a `dead_end`
intervention, resolve it exactly like Scenario 1 step 6 / `quickstart.md` step 6 (**Resume** at
`http://localhost:8100/interventions`); this is a real behavioral difference between providers,
not a bug in the fallback wiring itself.

### 3. Confirm the fallback is visible in evidence

```bash
uv run cua evidence show <run-id>
grep '"provider"' evidence/runs/<run-id>/log.jsonl
```

Expected: every `decision` line after the fallback point reads `"provider": "groq"` — a
reviewer can see exactly when and why the run fell back, per `data-model.md`'s
`DiscoveryDecision.provider`/`.model` fields.

### 4. Confirm the unfaulted, no-`GROQ_API_KEY` path is unchanged

```bash
uv run cua replay lookup-member-balance --param member_id=12345
```

Expected: succeeds exactly as in `quickstart.md` step 4 — `GROQ_API_KEY` being set has zero
effect on `cua replay` (no LLM is reachable from that path regardless, Constitution II), and
`cua discover` without a forced Gemini failure never touches Groq at all.

---

## A pre-existing gap noticed while writing this file (RESOLVED)

`quickstart.md` step 7 (cross-institution reuse) instructs running `cua replay
lookup-member-balance --institution variant_b ...` and expects
`capabilities/lookup-member-balance/overrides/variant_b.yaml` to exist — this file did not
exist when this note was first written (`git log --all` showed none was ever added), and even
committing a `target_overrides`-only file would not have closed the gap: once the checkpoint
fix landed (see manual-tests.md run history / `/REPORT.md` Cuts), `lookup-member-balance`'s
step-2 checkpoint and overall `success_condition` became real `text_present` checks tied to
`variant_a`'s exact rendered text (`"Member: Jordan Rivera (ID 12345)"`), and the override
schema at the time had no field to patch a checkpoint or success condition — only
`target_overrides` (control targets) and `outcome_overrides` (business outcomes), per FR-018's
literal text.

Fixed by extending `InstitutionOverride` with `checkpoint_overrides`/
`success_condition_override` (mirrors the existing `target_overrides` pattern exactly — see
`/REPORT.md` Heterogeneity & multi-tenant for the full reasoning) and committing
`capabilities/lookup-member-balance/overrides/variant_b.yaml`. Live-verified:

```bash
uv run cua serve-mock --institution variant_b --port 8000 &
uv run cua replay lookup-member-balance --institution variant_b --param member_id=12345
```

Expected (confirmed live): exit code 0, `success: {'savings_balance': '4,231.09'}`, one
`DriftWarning` on the relabeled "Find Member" button (resolved via role-based fallback, no
target override needed for it) — exactly the override-mediated success `quickstart.md` step 7
describes, now actually true rather than aspirational.
