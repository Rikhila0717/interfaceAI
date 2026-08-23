"""Risky/irreversible-action human-confirmation gating in the discovery loop (spec FR-029).
Tested against a fake `SurfaceAdapter` and a fake `DiscoveryLLM` — no network, no model
access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.loop import run_discovery
from cua.evidence.writer import EvidenceWriter
from cua.policy.models import AllowlistConfig, AllowlistEntry, RiskClass
from cua.surface.protocol import (
    Action,
    ActionResult,
    ClickAction,
    Observation,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"


def _observation(url: str = BASE_URL, *, state_hash: str = "h0") -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=[],
        screenshot_ref="",
        state_hash=state_hash,
        captured_at=datetime.now(UTC),
    )


def _submit_target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Submit",
        signals=[
            TargetSignal(kind="accessible_name", value="Submit", robustness_rank=0),
            TargetSignal(kind="dom_id", value="submitBtn", robustness_rank=1),
        ],
    )


class FakeAdapter:
    """A fake `SurfaceAdapter` recording every `act()` call so tests can assert whether the
    risky action was actually performed. Each observation gets a distinct `state_hash` (a
    monotonic counter) so the dead-end detector never mistakes real progress for a stall —
    the fake carries no real page state to hash."""

    def __init__(self) -> None:
        self.acted: list[Action] = []
        self._observation_count = 0

    def observe(self) -> Observation:
        self._observation_count += 1
        return _observation(state_hash=f"h{self._observation_count}")

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


class FakeLLM:
    """A fake `DiscoveryLLM` that offers the given risky action once, then declares the goal
    finished — `run_discovery()` only ever calls `.decide()` again if the first turn's action
    was actually performed (a declined/refused confirmation halts the run first)."""

    def __init__(self, first_action: Action) -> None:
        self._first_action = first_action
        self._calls = 0

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        self._calls += 1
        if self._calls == 1:
            return ActionDecision(
                action=self._first_action,
                reasoning="submitting the form",
                expected_postcondition="confirmation shown",
            )
        return FinishDecision(output_sources={}, observed_values={}, summary="done")


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def test_risky_action_declined_stops_the_run_without_acting(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    llm = FakeLLM(ClickAction(target=_submit_target()))

    run = run_discovery(
        goal="open a sub-account",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        confirm_risky_action=lambda action, risk_class: False,
    )

    assert run.stop_reason == "policy_refused"
    # Only the deterministic initial navigate happened — the declined risky click never did.
    assert len(adapter.acted) == 1
    assert adapter.acted[0].kind == "navigate"
    assert run.decisions == []


def test_risky_action_confirmed_proceeds_and_is_recorded_as_confirmed(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    llm = FakeLLM(ClickAction(target=_submit_target()))
    seen: list[tuple[Action, RiskClass]] = []

    def confirm(action: Action, risk_class: RiskClass) -> bool:
        seen.append((action, risk_class))
        return True

    run = run_discovery(
        goal="open a sub-account",
        target_entry_point=BASE_URL,
        run_id="r2",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r2"),
        policy=_policy(),
        confirm_risky_action=confirm,
    )

    assert run.stop_reason == "goal_reached"
    assert len(seen) == 1
    assert seen[0][1] == "risky_irreversible"
    assert len(run.decisions) == 1
    assert run.decisions[0].risk_class == "risky_irreversible"
    assert run.decisions[0].human_confirmed is True
    # The initial navigate plus the confirmed click.
    assert [a.kind for a in adapter.acted] == ["navigate", "click"]


def test_safe_action_never_asks_for_confirmation(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    search_target = TargetDescriptor(
        label="Search",
        signals=[
            TargetSignal(kind="accessible_name", value="Search", robustness_rank=0),
            TargetSignal(kind="dom_id", value="searchBtn", robustness_rank=1),
        ],
    )
    llm = FakeLLM(ClickAction(target=search_target))

    def confirm(action: Action, risk_class: RiskClass) -> bool:
        raise AssertionError("a safe action must never trigger a confirmation prompt")

    run = run_discovery(
        goal="search for a member",
        target_entry_point=BASE_URL,
        run_id="r3",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r3"),
        policy=_policy(),
        confirm_risky_action=confirm,
    )

    assert run.stop_reason == "goal_reached"
    assert run.decisions[0].human_confirmed is False
