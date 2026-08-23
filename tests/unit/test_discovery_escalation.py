"""Dead-end escalation in the discovery loop (spec FR-034, FR-038, FR-039, User Story 4).
Tested against a fake `SurfaceAdapter` and a fake `DiscoveryLLM`, with a second thread
playing the operator console over a real `LeaseStore` — no network, no model access, no real
browser, but genuine cross-"process" (cross-thread, same filesystem) coordination."""

from __future__ import annotations

import threading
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
    """Returns the SAME `state_hash` on the first two direct `observe()` calls made by the
    loop itself (genuinely stuck — no state change between consecutive steps) and a fresh
    one on every loop `observe()` call after that (progress, once the human has intervened).
    `act()`'s own post-action observation is a fixed, separate value — only the loop's own
    top-of-iteration `observe()` calls matter for dead-end detection."""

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
    """Offers one safe click, then declares the goal finished — `decide()` is only called
    twice in this scenario: once before the dead end, once after the human resumes."""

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


def test_dead_end_raises_an_intervention_and_resuming_continues_the_run(tmp_path: Path) -> None:
    adapter = StuckThenProgressingAdapter()
    llm = TwoTurnLLM()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        # Wait for the intervention to actually appear before resolving it — this exercises
        # the real polling/blocking wait, not a lucky race.
        deadline = threading.Event()
        while not console_side_store.list_open_interventions():
            deadline.wait(0.02)
        request = console_side_store.list_open_interventions()[0]
        assert request.reason == "no_progress"
        assert request.capability_name_or_goal == "search for a member"
        console_side_store.resume(
            request.run_id, note="page was just slow — nudged it and it moved on"
        )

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

    assert run.stop_reason == "goal_reached"
    # The lease ended up back with the agent, and the intervention was cleared.
    assert run_side_store.read_lease("r1").holder == "agent"
    assert run_side_store.list_open_interventions() == []


def test_operator_abort_stops_the_run_cleanly(tmp_path: Path) -> None:
    adapter = StuckThenProgressingAdapter()
    llm = TwoTurnLLM()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        while not console_side_store.list_open_interventions():
            threading.Event().wait(0.02)
        console_side_store.abort("r2", note="not worth continuing")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    run = run_discovery(
        goal="search for a member",
        target_entry_point=BASE_URL,
        run_id="r2",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r2"),
        policy=_policy(),
        dead_end_window=5,
        lease_store=run_side_store,
    )
    console_thread.join(timeout=5)

    assert run.stop_reason == "human_aborted"
    # The initial navigate plus the one click taken before the dead end was detected on the
    # following observation — the abort meant no further action was ever taken after that.
    assert [a.kind for a in adapter.acted] == ["navigate", "click"]


def test_operator_fail_reports_the_original_dead_end_reason(tmp_path: Path) -> None:
    adapter = StuckThenProgressingAdapter()
    llm = TwoTurnLLM()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        while not console_side_store.list_open_interventions():
            threading.Event().wait(0.02)
        console_side_store.fail("r3", note="this flow is genuinely broken")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    run = run_discovery(
        goal="search for a member",
        target_entry_point=BASE_URL,
        run_id="r3",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r3"),
        policy=_policy(),
        dead_end_window=5,
        lease_store=run_side_store,
    )
    console_thread.join(timeout=5)

    assert run.stop_reason == "dead_end"
