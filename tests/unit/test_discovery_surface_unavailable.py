"""`SurfaceUnavailableError` handling in the discovery loop. Found live: a headed browser left
idle during a `dead_end` human-escalation wait was no longer reachable on resume, and
`discovery/loop.py` let the resulting Playwright exception crash the whole process instead of
stopping cleanly. Tested against a fake `SurfaceAdapter` and a real `LeaseStore` over a second
thread playing the operator console — no network, no model access, no real browser."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path

from cua.control.lease import LeaseStore
from cua.discovery.llm_client import ActionDecision, DiscoveryTurn
from cua.discovery.loop import run_discovery
from cua.evidence.writer import EvidenceWriter
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import (
    Action,
    ActionResult,
    ClickAction,
    Observation,
    SurfaceUnavailableError,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"


def _observation(state_hash: str) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=BASE_URL,
        elements=[],
        screenshot_ref="",
        state_hash=state_hash,
        captured_at=datetime.now(UTC),
    )


class StuckThenGoneAdapter:
    """Returns the SAME `state_hash` on the loop's first two direct `observe()` calls
    (genuinely stuck), then raises `SurfaceUnavailableError` on every `observe()` call after
    that — simulating a browser that died while a human-escalation wait was pending, exactly
    as `evidence/runs/discover-d702e013/` shows live."""

    def __init__(self) -> None:
        self.acted: list[Action] = []
        self._loop_observe_count = 0

    def observe(self) -> Observation:
        self._loop_observe_count += 1
        if self._loop_observe_count <= 2:
            return _observation("stuck")
        raise SurfaceUnavailableError("Page is closed — browser no longer reachable.")

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=_observation("acted"))


class OneTurnLLM:
    """Offers one safe click — `decide()` should only ever be called once in this scenario,
    since the run stops for `surface_unavailable` before a second decision is ever needed."""

    def __init__(self) -> None:
        self.calls = 0

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        self.calls += 1
        target = TargetDescriptor(
            label="Search",
            signals=[
                TargetSignal(kind="accessible_name", value="Search", robustness_rank=0),
                TargetSignal(kind="dom_id", value="searchBtn", robustness_rank=1),
            ],
        )
        return ActionDecision(
            action=ClickAction(target=target),
            reasoning="searching",
            expected_postcondition="results shown",
        )


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def test_surface_gone_on_resume_stops_cleanly_instead_of_crashing(tmp_path: Path) -> None:
    adapter = StuckThenGoneAdapter()
    llm = OneTurnLLM()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        deadline = threading.Event()
        while not console_side_store.list_open_interventions():
            deadline.wait(0.02)
        request = console_side_store.list_open_interventions()[0]
        console_side_store.resume(request.run_id, note="looked fine, resuming")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    run = run_discovery(
        goal="search for a member",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        dead_end_window=5,
        lease_store=run_side_store,
    )
    console_thread.join(timeout=5)

    assert run.stop_reason == "surface_unavailable"
    assert llm.calls == 1


def test_surface_unavailable_on_the_very_first_observe_stops_cleanly(tmp_path: Path) -> None:
    class DeadOnArrivalAdapter:
        def observe(self) -> Observation:
            raise SurfaceUnavailableError("Page is closed before any observation was made.")

        def act(self, action: Action) -> ActionResult:
            return ActionResult(action=action, succeeded=True, post_observation=_observation("x"))

    run = run_discovery(
        goal="search for a member",
        target_entry_point=BASE_URL,
        run_id="r2",
        adapter=DeadOnArrivalAdapter(),
        llm_client=OneTurnLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r2"),
        policy=_policy(),
    )

    assert run.stop_reason == "surface_unavailable"
