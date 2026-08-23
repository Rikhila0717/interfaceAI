# CLI Contract

Single Typer app (`cua`), Rich-rendered output. This is the primary operator-facing interface
(spec FR-042). All commands write structured evidence (spec FR-032) regardless of outcome
[R5.1].

## `cua discover`

Start a discovery run (spec User Story 1). [R1.1, R1.2, R1.3, R1.4, R1.5, N1]

```text
cua discover --goal "look up member 12345 and read their current savings balance" \
             --target-url http://localhost:8000/ \
             --name lookup-member-balance \
             [--institution variant-a] \
             [--max-steps 40] [--timeout-seconds 300] \
             [--model gemini-flash-latest | gemini-flash-lite-latest]
```

- `--goal` (required): natural-language goal (FR-001).
- `--target-url` (required): entry point (FR-001).
- `--name` (required): capability name. If it already exists, this run's success creates a new
  **draft version** under that name (FR-049) rather than overwriting the current approved one.
  If omitted, the CLI proposes a slug derived from `--goal` and prompts for confirmation
  (spec Clarification Q1: name is operator-supplied or operator-confirmed, never silent).
- `--institution`: which mock console variant to run against (default: the first/primary).
- `--max-steps`, `--timeout-seconds`: stopping-condition budgets (FR-003).
- `--model`: overrides the default discovery model (Gemini; see `--fallback-model` below for
  the Groq side).
- **Output**: run ID, final `stop_reason`, and — on `goal_reached` — the path to the new draft
  artifact YAML. Exit code 0 only on `goal_reached`; nonzero otherwise, with `stop_reason`
  printed to stderr. `evidence/runs/<run_id>/log.jsonl`'s `decision` events record which
  provider/model produced each decision (see data-model.md `DiscoveryDecision`).
- **Requires**: `GEMINI_API_KEY` in the environment (never in the artifact or logs).
- **Optional — LLM provider fallback** (maps to no requirement ID; operational resilience
  addition, see research.md "LLM provider fallback"): if `GROQ_API_KEY` is also set, a Gemini
  failure (not a normal action failure — an actual provider-level error, after Gemini's own
  retry is exhausted) falls back to Groq (`meta-llama/llama-4-scout-17b-16e-instruct` by
  default, `--fallback-model` to override) for the remainder of that run. Absent
  `GROQ_API_KEY`, `cua discover` behaves exactly as it does today — Gemini-only, no fallback.

## `cua capabilities list`

Lists saved capabilities (FR-042). [R2.7]

```text
cua capabilities list [--name lookup-member-balance] [--all-versions]
```

Table columns: name, version, review_state, source_application, created_at. Without
`--all-versions`, shows one row per name (the current approved version, or latest draft if none
approved).

## `cua capabilities show`

```text
cua capabilities show <name> [--version N]
```

Renders the full artifact (steps, parameters, outputs, checkpoints, known outcomes, recovery
policies) in a human-readable form — this is the "human reviewer can understand it" surface
(FR-015, SC-008). [R2.7]

## `cua capabilities approve`

```text
cua capabilities approve <name> --version N [--note "reviewed by X"]
```

The explicit human approval action (FR-048). Moves `review_state` from `draft` to `approved`.
[R2.7]
Refuses if the artifact contains a step with `human_confirmed_when_recorded=False` classified
as risky/irreversible without an explicit `--force-unattended-risk-acknowledged` flag being
absent (i.e., default behavior surfaces the risk rather than silently approving it).

## `cua replay`

Deterministic replay (spec User Story 2) — **no LLM call is reachable from this code path**.
[R3.1, R3.2, R3.3, R3.4, R3.5, R3.6, R3.7, R3.8]

```text
cua replay <name> [--version N] [--institution variant-b] \
           --param member_id=12345 [--param ...]
```

- Parameters are validated against `input_parameters` before any action is taken.
- **Output**: one of three shapes per `ReplayResult` (success + outputs / business outcome code
  + description / hard failure with step+expected+observed), rendered as a Rich panel and also
  written as `result.json` in the run's evidence directory. Exit codes: `0` success, `2`
  business outcome (a legitimate, non-error answer — distinct from failure), `1` hard failure.

## `cua serve-mock`

```text
cua serve-mock [--institution variant-a|variant-b] [--port 8000] [--fault no_such_member|...]
```

Runs the mock legacy servicing console (FR-043–FR-047). `--fault` sets the initial
fault-injection toggle; it can also be changed per-request via query parameter (see
`contracts/mock-target-app.md`). [R1.5, N2]

## `cua serve-console`

```text
cua serve-console [--port 8100]
```

Runs the operator console (FR-041, FR-048's approval UI, escalation resume/abort/fail).
[R6.1, R6.2, R6.3, R6.4, R6.5, R6.6, R6.7]

## `cua evidence show`

```text
cua evidence show <run-id> [--step N]
```

Prints the structured log for a run and lists available screenshots/observation snapshots
(FR-032); with `--step`, opens that step's screenshot. [R5.1, R5.2, D4, D5, D6, D7]
