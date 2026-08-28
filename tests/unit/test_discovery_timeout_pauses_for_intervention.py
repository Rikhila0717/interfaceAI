"""`timeout_seconds` excludes time spent blocked waiting for a human to resolve a
`dead_end` intervention. Found live: a run whose own work took ~30s timed out the instant a
human resolved an escalation 4m49s later, because that whole wait counted against the same
budget meant to catch a runaway agent, not a human taking their time to deliberate — the
exact thing the escalation mechanism exists for. Tested against a fake `SurfaceAdapter` and a
real `LeaseStore` with a deliberately slow "operator" thread — no network, no model access,
no real browser."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from cua.control.lease import LeaseStore
from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.loop import run_discovery
from cua.evidence.writer import EvidenceWriter
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import (
    Action,
    ActionResult,
    ClickAction,
    Observation,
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


class StuckThenProgressingAdapter:
    """Same shape as `test_discovery_escalation.py`'s fixture: stuck on the loop's first two
    direct `observe()` calls, then a fresh hash on every call after that."""

    def __init__(self) -> None:
        self.acted: list[Action] = []
        self._loop_observe_count = 0

    def observe(self) -> Observation:
        self._loop_observe_count += 1
        count = self._loop_observe_count
        state_hash = "stuck" if count <= 2 else f"progress-{count}"
        return _observation(state_hash)

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=_observation("acted"))


class TwoTurnLLM:
    def __init__(self) -> None:
        self._calls = 0

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        self._calls += 1
        if self._calls == 1:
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
        return FinishDecision(output_sources={}, observed_values={}, summary="done")


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def test_slow_human_response_does_not_exhaust_the_timeout_budget(tmp_path: Path) -> None:
    """A deliberately-slow "operator" (1s) resolving against a budget (0.5s) too tight to
    survive that wait if it counted — proves the wait is genuinely excluded, not just
    generously covered by a loose budget."""
    adapter = StuckThenProgressingAdapter()
    llm = TwoTurnLLM()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def slow_operator_console() -> None:
        deadline = threading.Event()
        while not console_side_store.list_open_interventions():
            deadline.wait(0.02)
        time.sleep(1.0)  # deliberately exceeds timeout_seconds below
        request = console_side_store.list_open_interventions()[0]
        console_side_store.resume(request.run_id, note="took a while, but nothing was wrong")

    console_thread = threading.Thread(target=slow_operator_console)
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
        timeout_seconds=0.5,
        lease_store=run_side_store,
    )
    console_thread.join(timeout=5)

    assert run.stop_reason == "goal_reached"
