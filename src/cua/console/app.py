"""The operator console (spec User Story 4, FR-034, FR-036–FR-041; R6.1–R6.7) plus artifact
approval (FR-048, R2.7). A minimal, genuinely working FastAPI + Jinja2 + HTMX(-from-CDN) app —
not a co-browsing/proxy surface (contracts/operator-console.md: "the console coordinates the
lease, it does not proxy pixels"). Every handler here calls the same `LeaseStore`/
`ArtifactStore` logic the CLI and the discovery/replay executors themselves use — a thin HTTP
front end, never a second implementation of control-transfer or approval semantics
(Constitution IV)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from cua.artifact.store import ArtifactStore, FilesystemArtifactStore
from cua.control.lease import LeaseStore
from cua.policy.risk import classify_risk

_TEMPLATES_ROOT = Path(__file__).resolve().parent / "templates"


def create_app(*, evidence_dir: Path, capabilities_dir: Path) -> FastAPI:
    """Build the console app. `evidence_dir` is the SAME directory the stuck discovery/replay
    process writes to (`evidence/`) — the console and the run coordinate purely through the
    `LeaseStore` files under it, per process, no shared memory."""
    templates = Jinja2Templates(directory=str(_TEMPLATES_ROOT))
    lease_store = LeaseStore(evidence_dir)
    artifact_store: ArtifactStore = FilesystemArtifactStore(base_dir=capabilities_dir)

    app = FastAPI(title="CUA Operator Console")

    @app.get("/", response_class=RedirectResponse)
    async def root() -> RedirectResponse:
        return RedirectResponse("/interventions")

    @app.get("/interventions", response_class=HTMLResponse)
    async def list_interventions(request: Request) -> HTMLResponse:
        """R6.1. HTMX polls this same endpoint every few seconds; an `HX-Request` header
        (set automatically by HTMX, never by a plain browser navigation) means "just the
        fragment", the standard way to serve one endpoint for both the initial full page and
        subsequent polling swaps without duplicating the list-rendering logic."""
        interventions = lease_store.list_open_interventions()
        template = (
            "_interventions_table.html"
            if request.headers.get("hx-request")
            else "interventions_list.html"
        )
        return templates.TemplateResponse(request, template, {"interventions": interventions})

    @app.get("/interventions/{run_id}", response_class=HTMLResponse, response_model=None)
    async def show_intervention(request: Request, run_id: str) -> HTMLResponse | RedirectResponse:
        """R6.2. Full context: capability/goal, current step, current screen state and
        screenshot (FR-035)."""
        intervention = lease_store.get_intervention(run_id)
        if intervention is None:
            return RedirectResponse("/interventions", status_code=303)
        return templates.TemplateResponse(
            request, "intervention_detail.html", {"intervention": intervention}
        )

    @app.get("/interventions/{run_id}/screenshot", response_model=None)
    async def intervention_screenshot(run_id: str) -> Response:
        intervention = lease_store.get_intervention(run_id)
        if intervention is None or not intervention.observation.screenshot_ref:
            return Response(status_code=404)
        path = Path(intervention.observation.screenshot_ref)
        if not path.is_file():
            return Response(status_code=404)
        return FileResponse(path)

    @app.post("/interventions/{run_id}/resume", response_class=RedirectResponse)
    async def resume_intervention(
        run_id: str, note: Annotated[str, Form()] = ""
    ) -> RedirectResponse:
        """R6.4. Transfers control back to the agent (FR-038) — the stuck process's own
        `wait_for_resolution()` observes this and re-observes/re-verifies before continuing
        (FR-039); this handler only flips the lease and records the note (FR-040, R6.6)."""
        lease_store.resume(run_id, note=note)
        return RedirectResponse("/interventions", status_code=303)

    @app.post("/interventions/{run_id}/abort", response_class=RedirectResponse)
    async def abort_intervention(
        run_id: str, note: Annotated[str, Form()] = ""
    ) -> RedirectResponse:
        """R6.4, FR-041: ends the run cleanly — no further automated action."""
        lease_store.abort(run_id, note=note)
        return RedirectResponse("/interventions", status_code=303)

    @app.post("/interventions/{run_id}/fail", response_class=RedirectResponse)
    async def fail_intervention(run_id: str, note: Annotated[str, Form()] = "") -> RedirectResponse:
        """R6.4, FR-041: ends the run reporting a hard failure with the note attached."""
        lease_store.fail(run_id, note=note)
        return RedirectResponse("/interventions", status_code=303)

    @app.get(
        "/capabilities/{name}/versions/{version}/approve",
        response_class=HTMLResponse,
        response_model=None,
    )
    async def show_approval(
        request: Request, name: str, version: int
    ) -> HTMLResponse | RedirectResponse:
        """R2.7. Full artifact contents plus any risky/irreversible step flagged (FR-048)."""
        try:
            spec = artifact_store.load(name, version)
        except FileNotFoundError:
            return RedirectResponse("/interventions", status_code=303)
        risky_steps = [
            step
            for step in spec.steps
            if classify_risk(step.action_template) == "risky_irreversible"
        ]
        return templates.TemplateResponse(
            request, "approve.html", {"spec": spec, "risky_steps": risky_steps}
        )

    @app.post("/capabilities/{name}/versions/{version}/approve", response_class=RedirectResponse)
    async def approve_capability(
        name: str, version: int, note: Annotated[str, Form()] = ""
    ) -> RedirectResponse:
        """R2.7, R4.3. The one and only path that can set `review_state: approved` — calls
        `ArtifactStore.approve()`, the same method `cua capabilities approve` uses; no
        separate approval logic here (Constitution IV)."""
        artifact_store.approve(name, version, approved_by=note or None)
        return RedirectResponse(f"/capabilities/{name}/versions/{version}/approve", status_code=303)

    return app


__all__ = ["create_app"]
