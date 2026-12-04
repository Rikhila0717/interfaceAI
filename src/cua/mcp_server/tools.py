"""The three assistant-facing tool implementations (spec EXT-1, `contracts/mcp-tools.md`).
Plain, synchronous, SDK-independent functions — `mcp_server/server.py` is the only module
that knows about the `mcp` package; everything here is unit/contract-testable with a fake
`SurfaceAdapter` and no real browser, exactly like the rest of this codebase's
discovery/replay tests.

No model call is reachable from this module, directly or transitively (Constitution
Principle II) — it only ever reaches `cua.replay`/`cua.artifact`/`cua.control`/
`cua.policy`/`cua.evidence`, never `cua.discovery` or an LLM provider SDK. See
`tests/boundary/test_determinism_boundary.py`, extended to scan `cua.mcp_server` too."""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, cast

from cua.artifact.models import CapabilitySpec, ReviewState
from cua.artifact.store import ArtifactStore
from cua.control.lease import LeaseStore
from cua.control.run_lock import RunLockBusyError, release_run_lock, try_acquire_run_lock
from cua.evidence.writer import EvidenceWriter
from cua.mcp_server.models import (
    GetRunReportRequest,
    GetRunReportResult,
    GetRunReportStatus,
    ListWorkflowsResult,
    ReplayWorkflowRequest,
    ReplayWorkflowResult,
    WorkflowInputSummary,
    WorkflowSummary,
)
from cua.policy.models import AllowlistConfig
from cua.replay.executor import (
    ParameterValidationError,
    ReplayBusinessOutcome,
    ReplayHardFailure,
    ReplayResult,
    ReplaySuccess,
    replay_capability,
    validate_parameters,
)
from cua.surface.protocol import SurfaceAdapter

# Matches every run_id this codebase actually mints — f"discover-{uuid4().hex[:8]}" /
# f"replay-{uuid4().hex[:8]}" (cli/main.py). Tool input is untrusted, so this is checked
# before any path is ever touched (contracts/mcp-tools.md, get_run_report error case 1).
_RUN_ID_PATTERN = re.compile(r"^[a-z]+-[0-9a-f]{8}$")

_POLL_INTERVAL_SECONDS = 0.05
"""How often `replay_workflow` checks whether the in-flight replay has either finished or
raised an intervention, while it blocks the calling (tool-handler) thread — never the whole
server — waiting for one or the other (research.md's needs_human design)."""

BuildAdapter = Callable[[EvidenceWriter, LeaseStore, str], AbstractContextManager[SurfaceAdapter]]
"""Given this run's evidence writer, lease store, and run_id, return a context manager that
yields a ready `SurfaceAdapter` for the duration of one replay and tears it down afterward —
in production, a real Playwright browser (mirroring `cli/main.py`'s existing
`with sync_playwright() as p: ...` shape); in tests, a fake, no-browser adapter."""


def _approved_current_versions(specs: list[CapabilitySpec]) -> dict[str, CapabilitySpec]:
    """The current *approved* version of each name — never a draft, and never an older
    approved version if a newer one exists (spec FR-005: a draft-only workflow is
    indistinguishable from "does not exist" to an assistant)."""
    best: dict[str, CapabilitySpec] = {}
    for spec in specs:
        if spec.review_state != ReviewState.APPROVED:
            continue
        current = best.get(spec.name)
        if current is None or spec.version > current.version:
            best[spec.name] = spec
    return best


def list_workflows(store: ArtifactStore) -> ListWorkflowsResult:
    """Spec FR-001/FR-005."""
    approved = _approved_current_versions(store.list())
    workflows = [
        WorkflowSummary(
            name=spec.name,
            version=spec.version,
            description=spec.goal_description,
            inputs=[
                WorkflowInputSummary(
                    name=param.name,
                    type=param.type,
                    required=param.required,
                    secret=param.secret,
                    description=param.description,
                )
                for param in spec.input_parameters
            ],
        )
        for spec in sorted(approved.values(), key=lambda s: s.name)
    ]
    return ListWorkflowsResult(workflows=workflows)


def _map_replay_result(result: ReplayResult) -> ReplayWorkflowResult:
    if isinstance(result, ReplaySuccess):
        return ReplayWorkflowResult(
            status="success", outputs=result.outputs, drift_warnings=result.drift_warnings
        )
    if isinstance(result, ReplayBusinessOutcome):
        return ReplayWorkflowResult(
            status="business_outcome", code=result.code, description=result.description
        )
    assert isinstance(result, ReplayHardFailure)
    return ReplayWorkflowResult(
        status="hard_failure",
        failed_step_index=result.failed_step_index,
        expected=result.expected,
        observed=result.observed,
        error=result.error,
    )


def replay_workflow(
    request: ReplayWorkflowRequest,
    *,
    store: ArtifactStore,
    policy: AllowlistConfig,
    evidence_base_dir: Path,
    build_adapter: BuildAdapter,
    console_base_url: str = "http://127.0.0.1:8100",
) -> ReplayWorkflowResult:
    """Spec FR-002, FR-004, FR-006, FR-007, FR-008, FR-009, FR-010, FR-011.

    Every refusal below happens before any browser action — the real replay only starts once
    the workflow is known-and-approved and every supplied parameter is declared,
    non-secret, and valid. The run lock (spec FR-011) is acquired synchronously, before the
    browser launch, so a concurrent caller gets an immediate `busy` response rather than
    blocking. The replay itself runs on a background thread so this function can keep
    polling for an open human-decision intervention (spec FR-009) and return promptly with
    `needs_human` rather than blocking for however long a human takes to respond — the
    thread, and the run lock it holds, outlive this call in that case, exactly as a locally
    attended run would also stay parked waiting on the same operator console."""
    approved = _approved_current_versions(store.list())
    spec = approved.get(request.name)
    if spec is None:
        return ReplayWorkflowResult(
            status="refused", refusal_reason=f"no approved workflow named {request.name!r}"
        )

    declared = {param.name: param for param in spec.input_parameters}
    for key in request.params:
        if key not in declared:
            return ReplayWorkflowResult(
                status="refused",
                refusal_reason=f"{key!r} is not a declared input of {request.name!r}",
            )
        if declared[key].secret:
            return ReplayWorkflowResult(
                status="refused",
                refusal_reason=(
                    f"{key!r} is a secret input and cannot be supplied by an assistant; "
                    "it is resolved from the environment"
                ),
            )

    parameters: dict[str, object] = dict(request.params)
    try:
        validate_parameters(spec, parameters)
    except ParameterValidationError as exc:
        return ReplayWorkflowResult(status="refused", refusal_reason=str(exc))

    run_id = f"replay-{uuid.uuid4().hex[:8]}"
    try:
        lock_holder = try_acquire_run_lock(evidence_base_dir, run_id=run_id)
    except RunLockBusyError:
        return ReplayWorkflowResult(status="busy")

    evidence = EvidenceWriter(evidence_base_dir, run_id=run_id)
    lease_store = LeaseStore(evidence_base_dir)

    result_box: dict[str, ReplayResult] = {}
    error_box: dict[str, BaseException] = {}

    def _run() -> None:
        try:
            with build_adapter(evidence, lease_store, run_id) as adapter:
                result_box["result"] = replay_capability(
                    spec,
                    parameters=parameters,
                    adapter=adapter,
                    policy=policy,
                    evidence=evidence,
                    lease_store=lease_store,
                    run_id=run_id,
                )
        except BaseException as exc:  # noqa: BLE001 - surfaced to the caller below, not swallowed
            error_box["error"] = exc
        finally:
            release_run_lock(evidence_base_dir, lock_holder)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()

    while thread.is_alive():
        if lease_store.get_intervention(run_id) is not None:
            return ReplayWorkflowResult(
                status="needs_human",
                run_id=run_id,
                console_url=f"{console_base_url}/interventions/{run_id}",
            )
        time.sleep(_POLL_INTERVAL_SECONDS)
    thread.join()

    if "error" in error_box:
        raise error_box["error"]

    result = result_box["result"]
    evidence.write_result(result)
    return _map_replay_result(result)


def _status_from_result_payload(payload: dict[str, Any]) -> GetRunReportStatus:
    raw = payload.get("status")
    if raw in ("success", "business_outcome", "hard_failure"):
        return cast(GetRunReportStatus, raw)
    stop_reason = payload.get("stop_reason")
    if stop_reason == "goal_reached":
        return "success"
    if stop_reason is not None:
        return "hard_failure"
    return "unknown"


def get_run_report(request: GetRunReportRequest, *, evidence_base_dir: Path) -> GetRunReportResult:
    """Spec FR-003, FR-009. Tool input is untrusted by construction (an assistant could echo
    adversarial input from whatever it's connected to elsewhere) — `run_id` is validated
    against the exact pattern this codebase mints before any path is touched, and the
    resolved path is confirmed to stay inside `evidence/runs/` as a second, defense-in-depth
    check. Returns evidence file references, never raw bytes (contracts/mcp-tools.md)."""
    run_id = request.run_id
    if not _RUN_ID_PATTERN.fullmatch(run_id):
        return GetRunReportResult(run_id=run_id, status="unknown")

    runs_root = (evidence_base_dir / "runs").resolve()
    run_dir = (runs_root / run_id).resolve()
    try:
        run_dir.relative_to(runs_root)
    except ValueError:
        return GetRunReportResult(run_id=run_id, status="unknown")
    if not run_dir.is_dir():
        return GetRunReportResult(run_id=run_id, status="unknown")

    lease_store = LeaseStore(evidence_base_dir)
    intervention = lease_store.get_intervention(run_id)
    console_url = f"http://127.0.0.1:8100/interventions/{run_id}" if intervention else None

    result_path = run_dir / "result.json"
    result_summary: dict[str, str] | None = None
    status: GetRunReportStatus = "unknown"
    redacted_field_count: int | None = None
    if result_path.is_file():
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        result_summary = {key: json.dumps(value) for key, value in payload.items()}
        status = _status_from_result_payload(payload)
        raw_count = payload.get("redacted_field_count")
        redacted_field_count = raw_count if isinstance(raw_count, int) else None

    if intervention is not None:
        status = "needs_human"

    evidence_refs = sorted(str(path) for path in run_dir.glob("*") if path.is_file())
    return GetRunReportResult(
        run_id=run_id,
        status=status,
        redacted_field_count=redacted_field_count,
        result_summary=result_summary,
        evidence_refs=evidence_refs,
        console_url=console_url,
    )


@contextmanager
def playwright_adapter_factory(
    evidence: EvidenceWriter, lease_store: LeaseStore, run_id: str
) -> Iterator[SurfaceAdapter]:
    """The production `BuildAdapter`: launches a real headed Playwright browser for the
    duration of one replay, exactly mirroring `cli/main.py`'s existing
    `with sync_playwright() as p: ...` shape — just running on `replay_workflow`'s
    background thread instead of the CLI's main thread (Playwright's sync API must own the
    thread that drives it)."""
    from playwright.sync_api import sync_playwright

    from cua.surface.playwright_adapter import PlaywrightAdapter

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        page = browser.new_page()
        try:
            yield PlaywrightAdapter(
                page, run_id=run_id, screenshot_dir=evidence.run_dir, lease_store=lease_store
            )
        finally:
            browser.close()


__all__ = [
    "BuildAdapter",
    "get_run_report",
    "list_workflows",
    "playwright_adapter_factory",
    "replay_workflow",
]
