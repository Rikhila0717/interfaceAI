# Quickstart: Validating the Agent Harness Upgrade

Prerequisites: same as `specs/001-computer-use-automation/quickstart.md` — `.env` with
`GEMINI_API_KEY` (only needed for discovery/online trajectory runs; everything else works
without it), `uv sync` (or equivalent) to install dependencies including the new `mcp` package
and, if validating EXT-6, the `cua[otel]` extra.

Each section below is a runnable scenario that proves one success criterion from `spec.md`.
Full command/flag shapes are in `contracts/cli-additions.md` and `contracts/mcp-tools.md`;
this file sequences them, it doesn't redefine them.

## EXT-1 — SC-001, SC-002: assistant access to approved workflows

1. Ensure at least one approved workflow exists (e.g. the shipped
   `capabilities/lookup-member-balance/v1.yaml`, or `cua capabilities approve
   lookup-member-balance --version 1`).
2. Start the mock console in one terminal: `cua serve-mock`.
3. In another terminal, run `cua mcp-serve`.
4. From a third terminal, drive it with the MCP SDK's in-memory/stdio client (exactly what
   `tests/contract/mcp/` automates) and call, in order: `list_workflows` (confirm the approved
   workflow appears with its inputs; confirm any draft workflow does not), `replay_workflow`
   with a valid non-secret param (confirm a `success`/`business_outcome` result matching what
   `cua replay` would print for the same input), `get_run_report` with the run ID just
   produced (confirm it matches).
5. Run `pytest tests/boundary/test_determinism_boundary.py` — confirms SC-002: the extended
   scan of `cua.mcp_server` still finds zero forbidden imports, alongside the pre-existing
   `cua.replay` check.
6. While a `replay_workflow`/`cua replay` run is in flight, issue a second one — confirm
   `status: "busy"`.
7. Call `replay_workflow` with a secret-flagged param supplied — confirm `status: "refused"`
   and that the refusal message never echoes the value.

## EXT-2 — SC-003: redaction before the model sees anything

1. Run `cua discover --goal "..." --target-url "..."` against the mock console with a fault/
   field known to contain a credential- or PII-pattern-shaped value (or register one via the
   test-only `register_secret_value()` hook used in `tests/unit/test_pre_model_redaction.py`).
2. Inspect the actual prompt payload sent to the model for that step (unit test captures this
   directly against a fake `DiscoveryLLM`, rather than needing to intercept a real network
   call) — confirm the sensitive value is replaced, `ref`/`role` are intact, and the run still
   reaches `goal_reached`.
3. Confirm `evidence/runs/<run_id>/result.json` reports a `redacted_field_count > 0`.

## EXT-3 — SC-004: reusable workflow with two different input values

1. Run one discovery that types a distinctive literal value (e.g. a member ID) into a field.
2. Save it with `cua discover ... --bind member_id=<the literal>:string`.
3. Inspect the saved artifact: the typed field's `action_template.value` AND its own
   `checkpoint.condition.value` should both read `"{member_id}"`, never the literal — confirms
   `distill.py` parameterizes the checkpoint, not just the action (a real bug this feature's
   own integration test found and fixed; see `/REPORT.md` Cuts).
4. `cua replay <name> --param member_id=11111` — confirm success with that member's data.
5. `cua replay <name> --param member_id=22222` with a genuinely *different* member ID.
   **Known, honestly-recorded limitation** (see `/REPORT.md` Cuts): if any step *after* the
   typed field has an auto-derived `text_present` checkpoint built from that member's own
   looked-up data (e.g. their name), step 5 will escalate to a human
   (`unrecoverable_condition`) instead of succeeding — the typed field's own checkpoint
   generalizes correctly; a later step's checkpoint built from record-specific page content
   does not. `tests/integration/test_parameter_bindings_replay.py` demonstrates the intended,
   working behavior using a hand-crafted generic observation marker for that later step,
   proving the binding *plumbing* itself is correct; it does not claim every real discovery
   run's auto-derived checkpoint generalizes unconditionally.
6. Repeat with a `--bind balance_pin=PIN_ENV_VAR:string:secret`-style secret binding (exact
   flag syntax per `contracts/cli-additions.md`) — confirm the env var name, not a value,
   ends up in the saved YAML, and that replay resolves the real value only from the
   environment.

## EXT-4 — SC-005: reliability report across workflows and variations

```text
cua eval reliability --workflow lookup-member-balance --variation variant_b \
  --variation validation_error --repeats 2 --threshold 0.5 --out evidence/evals/
```

Confirm the Markdown/JSON report lists both variations tried by name, breaks success down
overall/per-workflow/per-variation, and separates business outcomes from hard failures. Rerun
with `--threshold 1.1` to confirm a deliberately-unreachable threshold produces a non-zero exit.

## EXT-5a — SC-008: a new hook blocks an action with no loop edits

1. `tests/unit/test_harness_hooks.py` registers a throwaway `ToolCallHook` subclass that denies
   every action, against both a discovery run and a replay run, with **zero** changes to
   `discovery/loop.py`/`replay/executor.py` beyond the one-time wiring already in place —
   confirm the action is blocked both times.
2. Confirm (same test file) that the three built-in hooks still run in their fixed priority
   order and that a hook raising an exception is treated as a `Deny`.

## EXT-5b — SC-007: killed discovery resumes without repeating a step

1. Start `cua discover --goal "..." --target-url "..."` in the background.
2. Once `evidence/runs/<run_id>/checkpoint.json` shows at least one completed step, kill the
   process (`SIGKILL`, simulating a crash — this is exactly
   `tests/integration/test_discovery_crash_resume.py`).
3. `cua discover --resume <run_id>` — confirm it does not re-execute the completed step(s) and
   proceeds to `goal_reached`.

## EXT-5c — SC-006: trajectory report, baseline and comparison

1. **Before** `harness/hooks.py` is wired into `discovery/loop.py` and before
   `discovery/checkpoint.py` lands: `cua eval trajectory --goal "..." --target-url "..."
   --runs 10` → commit the resulting report under `evidence/evals/` as the baseline.
2. **After** both land: run the identical command again (same goal/target/N) → the
   post-change report.
3. Confirm both reports exist, both have `len(runs) >= 10`, and any before/after claim in
   `/REPORT.md` cites both numbers honestly, in whichever direction they actually went.

## EXT-6 — optional: trace export

1. With the setting disabled (default), run a discovery and confirm no OTLP traffic occurs and
   `log.jsonl` is written exactly as always.
2. Enable the setting, point `otlp_endpoint` at a local collector (or a test double), run a
   discovery with at least one model call, and confirm spans arrive carrying cost/latency and
   that any sensitive value present in a step does not appear in them — while `log.jsonl` is
   still written identically to step 1.
