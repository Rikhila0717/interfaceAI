# Capability Catalog Contract — STRETCH GOAL

> **Status: not core scope.** Per the plan input: "Stretch goal, only after the full core
> thread works end to end... Do not begin any other stretch goal." This contract exists so the
> shape is agreed on ahead of time, but no task in `tasks.md` for this should be started before
> every core (P1–P3) user story from `spec.md` is implemented, tested, and evidenced. This maps
> to no requirement ID in `docs/requirements-traceability.md` and must not be treated as one —
> if implemented, record it explicitly as a stretch addition in `/REPORT.md`, not folded into
> the traceability table as if it were required.

Two additional FastAPI endpoints (could be added to the operator console app or a new tiny
app — decide at implementation time) that expose the existing `ArtifactStore` as a callable
capability catalog for an external AI agent caller, reusing `CapabilitySpec`'s existing typed
input/output contracts with no new schema design:

## `GET /catalog/capabilities`

Returns a JSON array, one entry per `(name, current-approved-version)`, each shaped as a JSON
Schema "tool definition" (name, description from `goal_description`, parameters schema derived
directly from `input_parameters`, and a documented output schema derived from `outputs`) —
generated from the same Pydantic models as the artifact's own JSON Schema (`artifact/schema_export.py`),
not a hand-maintained second schema.

## `POST /catalog/capabilities/{name}/invoke`

Body: typed arguments matching that capability's `input_parameters`. Internally this is a thin
wrapper that constructs a `ReplayRequest` and calls the same `replay/executor.py` used by
`cua replay` — **no new execution path**, only a new typed HTTP entry point onto the existing
one. Returns the same `ReplayResult` shape, JSON-encoded.

## Evidence requirement if built

One recorded invocation via this endpoint, saved under `/evidence/`, demonstrating that the
HTTP path produces the same `ReplayResult` shape as the CLI path for an equivalent request.
