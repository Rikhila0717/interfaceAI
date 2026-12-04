# Evidence

Real, committed evidence from live runs against the real mock console — nothing here is
synthetic or hand-authored (spec: "a thin but real version of every capability... anything
deliberately minimal, stubbed or mocked must be intentional and documented", see `/REPORT.md`
Cuts for what is).

- `example-artifact/lookup-member-balance-v1.yaml` — the capability artifact produced by the
  discovery run below (D4). The live copy the system actually replays from lives at
  `capabilities/lookup-member-balance/v1.yaml`; this is a stable, evidence-directory copy of
  the same file.
- `runs/discover-5545f083/` — a genuine `GEMINI_API_KEY`-driven discovery run (model:
  `gemini-2.5-flash`) against the real, live mock console: structured log, per-step
  screenshots, and observation snapshots (D5, N1). `stop_reason: goal_reached`.
- `runs/replay-c5dfe66a/` — a successful deterministic replay of the resulting artifact, run
  with `GEMINI_API_KEY` unset (D6). `status: success`, `outputs.savings_balance: "4,231.09"`
  — the same value the discovery run itself observed.
- `runs/replay-e9c02bee/` — a replay that hits a genuine exceptional state (D7): the mock
  console's `no_such_member` fault was active, so the declared output could not be found on
  screen. The run correctly escalated to a human via a real, separately-running
  `cua serve-console` (not a synthetic/mocked escalation — `GET /interventions` listed it,
  `POST .../fail` resolved it with a note) rather than silently mis-reporting success or
  crashing with an unhandled exception. `log.jsonl` shows `intervention_raised` →
  `intervention_resolved` (`kind: failed`); `result.json` reports the final
  `ReplayHardFailure` with the operator's note attached.
- `runs/replay-e57d53a8/` — bonus evidence, not a required deliverable: the same real artifact
  replayed against the differently-branded `variant_b` mock console with no override
  registered. Succeeds via the locator ladder's drift-tolerant fallback (a relabeled button
  resolved anyway, reported as a `DriftWarning`) — a real-artifact confirmation of the
  cross-institution reuse finding in `/REPORT.md` Heterogeneity & multi-tenant.

See `/REPORT.md` for the architecture writeup this evidence supports and
`docs/requirements-traceability.md` for the full requirement-by-requirement trace.
