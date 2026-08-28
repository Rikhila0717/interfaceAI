"""`loop.py`'s bounded `history_summary` (`HISTORY_WINDOW`) and `LLMUnavailableError` handling
— added after a live run found the unboundedly-growing history contributing to Groq
free-tier rate-limit exhaustion, and a raw `groq.RateLimitError` crashing the process
uncaught (beyond assignment scope, see research.md "LLM provider fallback"). Tested against a
fake `SurfaceAdapter` and a fake `DiscoveryLLM` — no network, no model access, no real
browser."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.llm_client import LLMUnavailableError as LLMUnavailable
from cua.discovery.loop import HISTORY_WINDOW, run_discovery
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


def _target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Next",
        signals=[
            TargetSignal(kind="accessible_name", value="Next", robustness_rank=0),
            TargetSignal(kind="dom_id", value="nextBtn", robustness_rank=1),
        ],
    )


class AlwaysProgressingAdapter:
    """A fresh `state_hash` every call — genuine progress each step, never a dead end, so
    the run keeps going long enough to exceed `HISTORY_WINDOW`."""

    def __init__(self) -> None:
        self._count = 0

    def observe(self) -> Observation:
        self._count += 1
        return _observation(f"state-{self._count}")

    def act(self, action: Action) -> ActionResult:
        return ActionResult(
            action=action, succeeded=True, post_observation=_observation("acted")
        )


class RecordsHistoryThenFinishesLLM:
    """Clicks repeatedly, recording the `history_summary` it was given on every call, then
    declares the goal finished once enough steps have passed to exceed the window twice
    over — enough to prove both the growth phase and the steady-state bounded phase."""

    def __init__(self, *, finish_after: int) -> None:
        self.received_history: list[str] = []
        self._calls = 0
        self._finish_after = finish_after

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes
        self._calls += 1
        self.received_history.append(history_summary)
        if self._calls > self._finish_after:
            return FinishDecision(output_sources={}, observed_values={}, summary="done")
        return ActionDecision(
            action=ClickAction(target=_target()),
            reasoning=f"step {self._calls}",
            expected_postcondition="progressed",
        )


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def test_history_summary_is_bounded_once_a_run_exceeds_the_window(tmp_path: Path) -> None:
    llm = RecordsHistoryThenFinishesLLM(finish_after=HISTORY_WINDOW + 5)

    run = run_discovery(
        goal="do a long multi-step task",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=AlwaysProgressingAdapter(),
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        max_steps=HISTORY_WINDOW + 10,
    )

    assert run.stop_reason == "goal_reached"
    assert len(llm.received_history) == HISTORY_WINDOW + 6

    # Before the window fills, no truncation marker and history grows every call.
    assert llm.received_history[0] == ""
    assert "omitted" not in llm.received_history[1]
    assert llm.received_history[HISTORY_WINDOW - 1].count("\n") == HISTORY_WINDOW - 2

    # Once decisions exceed the window, every later call is capped at HISTORY_WINDOW lines
    # of real history plus exactly one omission-marker line — never unboundedly growing.
    # (HISTORY_WINDOW real lines + 1 marker line = HISTORY_WINDOW + 1 lines = HISTORY_WINDOW
    # newline separators.)
    last = llm.received_history[-1]
    assert "earlier step(s) omitted" in last
    assert last.count("\n") == HISTORY_WINDOW


def test_llm_unavailable_stops_cleanly_instead_of_crashing(tmp_path: Path) -> None:
    class AlwaysUnavailableLLM:
        def decide(
            self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
        ) -> DiscoveryTurn:
            del goal, elements, screenshot_bytes, history_summary
            raise LLMUnavailable("Groq API unavailable after retries: rate limited")

    run = run_discovery(
        goal="do something",
        target_entry_point=BASE_URL,
        run_id="r2",
        adapter=AlwaysProgressingAdapter(),
        llm_client=AlwaysUnavailableLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r2"),
        policy=_policy(),
    )

    assert run.stop_reason == "llm_unavailable"
