# Contract: MCP Tools (EXT-1)

Server: `cua mcp-serve` (stdio transport, `FastMCP`). Exactly three tools. This contract is
what `tests/contract/mcp/` pins — tool names, input/output JSON Schemas (via the SDK's
in-memory client session's `list_tools()`), and every error case below. Changing a tool's name
or shape is a breaking change to this contract and must be a deliberate, reviewed decision, not
an incidental refactor.

## Tool: `list_workflows`

**Input**: none (empty object).

**Output** (`ListWorkflowsResult`, data-model.md):

```json
{
  "workflows": [
    {
      "name": "lookup-member-balance",
      "version": 2,
      "description": "Look up a member's savings balance by member ID.",
      "inputs": [
        {"name": "member_id", "type": "string", "required": true, "secret": false, "description": "The member ID to look up."}
      ]
    }
  ]
}
```

**Behavior**:
- Returns exactly the set of workflows whose *current* version (per `ArtifactStore`'s existing
  "approved if one exists, else latest draft" resolution — but filtered to **approved-only**
  here) has `review_state == "approved"`.
- A workflow with only draft versions is **absent** — not listed with an empty/null state, not
  flagged "draft" — genuinely indistinguishable from "does not exist" (spec FR-005, Edge Cases).
- Never raises; an empty `capabilities/` directory returns `{"workflows": []}`.

## Tool: `replay_workflow`

**Input** (`ReplayWorkflowRequest`, data-model.md):

```json
{"name": "lookup-member-balance", "params": {"member_id": "12345"}}
```

**Output** (`ReplayWorkflowResult`, data-model.md) — `status` discriminates the shape. Exactly
one of:

| `status` | When | Populated fields |
|---|---|---|
| `success` | Replay completed, success condition met | `outputs`, `drift_warnings` |
| `business_outcome` | A known, named business outcome matched | `code`, `description` |
| `hard_failure` | Unrecoverable condition, no console attached/available for escalation | `failed_step_index`, `expected`, `observed`, `error` |
| `busy` | The shared run lock (research.md §2) was already held by another run | — |
| `needs_human` | The run escalated and is now parked waiting on a human | `run_id`, `console_url` |
| `refused` | See Error cases below — refused before any browser action | `refusal_reason` |

**Error cases** (all surface as `status: "refused"` with a specific `refusal_reason`, never a
raw MCP protocol-level error, never a crash/hang):

1. **Unknown workflow name** — `refusal_reason: "no approved workflow named '<name>'"`.
2. **Draft-only workflow name** — identical message to (1); a draft's existence is never
   revealed (FR-005).
3. **Missing required, non-secret param** — `refusal_reason: "missing required parameter
   '<param>'"` (same message `ParameterValidationError` already produces).
4. **Invalid param value** (fails `ValidationRule`) — `refusal_reason` carries the same text
   `ParameterValidationError` already produces (pattern/enum/range mismatch).
5. **Param name not declared on the workflow** — `refusal_reason: "'<param>' is not a declared
   input of '<name>'"`.
6. **Secret-flagged param supplied in `params`** — `refusal_reason: "'<param>' is a secret
   input and cannot be supplied by an assistant; it is resolved from the environment"` — checked
   and refused **before** `replay_capability()` is called, so no browser action and no
   environment lookup occurs for this request at all.
7. **Destination/action outside the allowlist, mid-replay** — not a `refused` result: a
   step's `authorize()` refusal inside `replay_capability()` is the same unrecoverable
   condition any other mid-replay failure is (it matches no known business outcome and no
   recovery policy), so it goes through the identical escalation path — surfacing as
   `needs_human` while unresolved, and as `hard_failure` if a human then aborts or fails it.
   This is deliberately identical to what a locally-attended run would do for the same
   workflow (FR-006) — there is no second, weaker allowlist check, and no third result shape
   invented just for this entry point.
8. **Risky step not confirmed-when-recorded and approved** — the existing
   `replay_capability()` refusal (`"refused: risky/irreversible step may not run unattended"`)
   surfaces as `hard_failure`, identical to the CLI's own behavior for the same workflow (FR-002
   requires the *same* three-way result shape the CLI gets — a risky-step refusal is a
   `hard_failure` on the CLI too, not a fourth category).

**Concurrency**: exactly one in-flight `replay_workflow` (or CLI `cua discover`/`cua replay`)
run at a time, enforced by the cross-process run lock (research.md §2). A second call made
while one is active returns `status: "busy"` immediately — it never blocks waiting for the
first to finish, and it never corrupts or interferes with the in-progress run.

**needs_human**: if, during the call, the run raises an `InterventionRequest` and parks itself
waiting for `LeaseStore.wait_for_resolution()`, the tool call returns promptly with
`status: "needs_human"`, `run_id`, and `console_url` (e.g.
`"http://127.0.0.1:8100/interventions/<run_id>"`) rather than blocking the MCP call until a
human resolves it on a separate console (which could be arbitrarily long, and would violate "it
must not hang or crash" for the assistant process).

## Tool: `get_run_report`

**Input** (`GetRunReportRequest`, data-model.md):

```json
{"run_id": "replay-c5dfe66a"}
```

**Output** (`GetRunReportResult`, data-model.md) — see data-model.md for the full shape.
`result_summary` is the already-redacted `result.json` content for that run (never raw file
bytes); `evidence_refs` are paths/URLs, not embedded content.

**Error cases**:

1. **`run_id` fails the strict pattern `^[a-z]+-[0-9a-f]{8}$`** — refused, no filesystem access
   attempted at all.
2. **`run_id` resolves to a path outside `evidence/runs/`** (defense-in-depth even though the
   pattern above already prevents traversal characters) — refused, no filesystem access.
3. **No such run directory** — `status: "unknown"`.
4. **Run has an open intervention** — `status: "needs_human"`, `console_url` populated,
   `result_summary`/`evidence_refs` still populated with whatever evidence exists so far.

## Cross-cutting

- **Trust boundary**: no additional authentication token/login is required to call any of the
  three tools beyond whatever already gates launching `cua mcp-serve` locally (spec
  Clarifications, FR-013a) — identical trust boundary to the local CLI.
- **No model call**: `cua.mcp_server` never imports `cua.discovery` or any LLM provider SDK,
  directly or transitively — enforced by extending
  `tests/boundary/test_determinism_boundary.py` to also scan `cua.mcp_server` with the same
  `FORBIDDEN_PREFIXES` list used for `cua.replay`.
- **Secrets never echoed**: no tool response, in any case above, ever contains a secret
  parameter's value or name-as-supplied in a way that reveals it; refusal messages name only
  the *parameter name*, never a value.
