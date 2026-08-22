"""The mock legacy credit-union servicing console (spec FR-043–FR-047): the surface being
automated. Deliberately hostile markup — a top frameset with a nested content iframe,
table-based layout, inline event handlers, non-semantic markup, no `data-testid`
attributes, duplicated non-unique field names — so discovery/replay cannot rely on modern,
developer-friendly selectors. Not part of the automation system's own API surface; see
`contracts/mock-target-app.md`."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from cua.mock_target.data import get_member
from cua.mock_target.faults import (
    VALID_FAULTS,
    FaultKind,
    get_session_fault,
    set_session_fault,
)

_TEMPLATES_ROOT = Path(__file__).resolve().parent / "templates"
SESSION_COOKIE = "cua_session"


def create_app(institution: str = "variant_a") -> FastAPI:
    """Build the mock console app for one institution variant. `variant_a` and `variant_b`
    (User Story 5) share every route defined here; only the templates directory differs."""
    templates = Jinja2Templates(directory=str(_TEMPLATES_ROOT / institution))
    app = FastAPI(title=f"Mock Legacy CU Console ({institution})")

    @app.middleware("http")
    async def session_cookie_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # The single choke point for session identity: route handlers below read
        # `request.state.session_id`, and the cookie is stamped onto whichever concrete
        # Response object the handler actually returns. Setting `set_cookie` on an
        # injected `Response` dependency parameter does NOT persist when a handler returns
        # a different Response instance (TemplateResponse/RedirectResponse, as every route
        # here does) — that cookie is silently dropped by FastAPI. Middleware is the only
        # place guaranteed to see the real outgoing response.
        session_id = request.cookies.get(SESSION_COOKIE) or uuid.uuid4().hex
        request.state.session_id = session_id
        response: Response = await call_next(request)
        response.set_cookie(SESSION_COOKIE, session_id)
        return response

    def _resolve_fault(request: Request, fault: str | None) -> FaultKind:
        session_id: str = request.state.session_id
        if fault is not None and fault in VALID_FAULTS:
            set_session_fault(session_id, fault)  # type: ignore[arg-type]
        return get_session_fault(session_id)

    @app.get("/", response_class=HTMLResponse)
    async def frameset(request: Request, fault: str | None = Query(default=None)) -> HTMLResponse:
        _resolve_fault(request, fault)
        return templates.TemplateResponse(request, "frameset.html", {})

    @app.get("/frame/top", response_class=HTMLResponse)
    async def top_frame(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "top_frame.html", {})

    @app.get("/expired-session", response_class=HTMLResponse)
    async def expired_session(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "expired_session.html", {})

    @app.get("/frame/search", response_class=HTMLResponse, response_model=None)
    async def search_frame(
        request: Request, fault: str | None = Query(default=None)
    ) -> HTMLResponse | RedirectResponse:
        active_fault = _resolve_fault(request, fault)
        if active_fault == "expired_session":
            return RedirectResponse("/expired-session", status_code=302)
        if active_fault == "permission_denied":
            return templates.TemplateResponse(
                request, "permission_denied.html", {}, status_code=403
            )
        if active_fault == "slow_load":
            await asyncio.sleep(2.0)
        return templates.TemplateResponse(request, "search.html", {})

    @app.post("/search", response_model=None)
    async def do_search(
        request: Request, fault: str | None = Query(default=None)
    ) -> RedirectResponse | HTMLResponse:
        # The search page deliberately has two fields named "memberId" (FR-044: duplicated
        # non-unique field names). FastAPI's automatic Form(...) binding for a scalar `str`
        # rejects a form with more than one value for that key (422) — exactly the kind of
        # real runtime quirk this mock exists to exercise — so the raw form is parsed
        # manually here, taking the first non-empty submitted value, the way a real legacy
        # server-side handler tolerating this markup pattern would.
        form = await request.form()
        candidates = [str(v) for v in form.getlist("memberId") if str(v)]
        member_id = candidates[0] if candidates else ""
        active_fault = _resolve_fault(request, fault)
        if active_fault == "expired_session":
            return RedirectResponse("/expired-session", status_code=302)
        if active_fault == "permission_denied":
            return templates.TemplateResponse(
                request, "permission_denied.html", {}, status_code=403
            )
        if active_fault == "no_such_member" or not member_id or get_member(member_id) is None:
            return templates.TemplateResponse(
                request, "not_found.html", {"member_id": member_id}, status_code=404
            )
        return RedirectResponse(f"/members/{member_id}", status_code=303)

    @app.get("/members/{member_id}", response_class=HTMLResponse, response_model=None)
    async def member_detail(
        request: Request, member_id: str, fault: str | None = Query(default=None)
    ) -> HTMLResponse | RedirectResponse:
        active_fault = _resolve_fault(request, fault)
        if active_fault == "expired_session":
            return RedirectResponse("/expired-session", status_code=302)
        if active_fault == "permission_denied":
            return templates.TemplateResponse(
                request, "permission_denied.html", {}, status_code=403
            )
        member = get_member(member_id)
        if member is None or active_fault == "no_such_member":
            return templates.TemplateResponse(
                request, "not_found.html", {"member_id": member_id}, status_code=404
            )
        return templates.TemplateResponse(request, "member_detail.html", {"member": member})

    @app.get("/members/{member_id}/balances", response_class=HTMLResponse, response_model=None)
    async def member_balances(
        request: Request, member_id: str, fault: str | None = Query(default=None)
    ) -> HTMLResponse | RedirectResponse:
        """Rendered inside the nested content iframe on the member detail page."""
        active_fault = _resolve_fault(request, fault)
        if active_fault == "expired_session":
            return RedirectResponse("/expired-session", status_code=302)
        if active_fault == "slow_load":
            await asyncio.sleep(2.0)
        member = get_member(member_id)
        if member is None:
            return templates.TemplateResponse(
                request, "not_found.html", {"member_id": member_id}, status_code=404
            )
        return templates.TemplateResponse(request, "balances_frame.html", {"member": member})

    @app.get(
        "/members/{member_id}/new-sub-account", response_class=HTMLResponse, response_model=None
    )
    async def new_sub_account_form(
        request: Request, member_id: str, fault: str | None = Query(default=None)
    ) -> HTMLResponse | RedirectResponse:
        active_fault = _resolve_fault(request, fault)
        if active_fault == "expired_session":
            return RedirectResponse("/expired-session", status_code=302)
        if active_fault == "permission_denied":
            return templates.TemplateResponse(
                request, "permission_denied.html", {}, status_code=403
            )
        member = get_member(member_id)
        if member is None:
            return templates.TemplateResponse(
                request, "not_found.html", {"member_id": member_id}, status_code=404
            )
        return templates.TemplateResponse(
            request, "new_sub_account.html", {"member": member, "errors": {}}
        )

    @app.post(
        "/members/{member_id}/new-sub-account", response_class=HTMLResponse, response_model=None
    )
    async def submit_sub_account(
        request: Request,
        member_id: str,
        accountType: Annotated[str, Form()] = "",
        initialDeposit: Annotated[str, Form()] = "",
        nickname: Annotated[str, Form()] = "",
        fault: str | None = Query(default=None),
    ) -> HTMLResponse | RedirectResponse:
        active_fault = _resolve_fault(request, fault)
        if active_fault == "expired_session":
            return RedirectResponse("/expired-session", status_code=302)
        if active_fault == "permission_denied":
            return templates.TemplateResponse(
                request, "permission_denied.html", {}, status_code=403
            )
        member = get_member(member_id)
        if member is None:
            return templates.TemplateResponse(
                request, "not_found.html", {"member_id": member_id}, status_code=404
            )

        errors: dict[str, str] = {}
        if active_fault == "validation_error":
            errors["initialDeposit"] = "Initial deposit must be at least $25.00"
        elif not initialDeposit.replace(".", "", 1).isdigit():
            errors["initialDeposit"] = "Initial deposit must be a number"
        elif float(initialDeposit) < 25:
            errors["initialDeposit"] = "Initial deposit must be at least $25.00"

        if errors:
            return templates.TemplateResponse(
                request,
                "new_sub_account.html",
                {
                    "member": member,
                    "errors": errors,
                    "accountType": accountType,
                    "initialDeposit": initialDeposit,
                    "nickname": nickname,
                },
                status_code=400,
            )

        return templates.TemplateResponse(
            request,
            "confirmation.html",
            {
                "member": member,
                "accountType": accountType,
                "initialDeposit": initialDeposit,
                "nickname": nickname,
                "show_dialog": active_fault == "unexpected_dialog",
            },
        )

    return app


app = create_app()
