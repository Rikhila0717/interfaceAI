"""Unrecoverable-condition escalation in replay (spec FR-034, FR-038, FR-039, User Story 4).
Tested against a fake `SurfaceAdapter`, with a second thread playing the operator console
over a real `LeaseStore` — no network, no model access, no real browser, but genuine
cross-"process" (cross-thread, same filesystem) coordination."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path

from cua.artifact.models import CapabilitySpec, Checkpoint, CheckpointCondition, StepSpec
from cua.control.lease import LeaseStore
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ReplayHardFailure, ReplaySuccess, replay_capability
from cua.surface.protocol import Action, ActionResult, NavigateAction, Observation

BROKEN_URL = "http://x/broken"


def _observation(url: str) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=[],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


class FlakyAdapter:
    """Reports `/broken` until `.fixed` is set — standing in for a human manually resolving
    whatever the live page was stuck on."""

    def __init__(self) -> None:
        self.acted: list[Action] = []
        self.fixed = False

    def observe(self) -> Observation:
        return _observation("http://x/fixed" if self.fixed else BROKEN_URL)

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


def _spec() -> CapabilitySpec:
    step = StepSpec(
        index=0,
        action_template=NavigateAction(url=BROKEN_URL),
        checkpoint=Checkpoint(
            description="page fixed",
            condition=CheckpointCondition(kind="url_matches", value="/fixed"),
        ),
    )
    return CapabilitySpec(
        name="cap",
        version=1,
        schema_version="1.0",
        content_hash="h",
        source_application="app",
        source_application_version="1.0",
        goal_description="g",
        steps=[step],
        success_condition=step.checkpoint,
        created_at=datetime.now(UTC),
    )


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BROKEN_URL}*")])


def _wait_for_intervention(store: LeaseStore) -> None:
    while not store.list_open_interventions():
        threading.Event().wait(0.02)


def test_unrecoverable_condition_escalates_and_resuming_retries_the_step(tmp_path: Path) -> None:
    adapter = FlakyAdapter()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        _wait_for_intervention(console_side_store)
        request = console_side_store.list_open_interventions()[0]
        assert request.reason == "unrecoverable_condition"
        assert request.capability_name_or_goal == "cap"
        adapter.fixed = True  # the human fixed the live page
        console_side_store.resume("r1", note="dismissed the stray dialog")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    result = replay_capability(
        _spec(),
        parameters={},
        adapter=adapter,
        policy=_policy(),
        lease_store=run_side_store,
        run_id="r1",
    )
    console_thread.join(timeout=5)

    assert isinstance(result, ReplaySuccess)
    assert run_side_store.read_lease("r1").holder == "agent"
    assert run_side_store.list_open_interventions() == []


def test_operator_abort_reports_a_hard_failure_naming_the_operator(tmp_path: Path) -> None:
    adapter = FlakyAdapter()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        _wait_for_intervention(console_side_store)
        console_side_store.abort("r2", note="not worth continuing")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    result = replay_capability(
        _spec(),
        parameters={},
        adapter=adapter,
        policy=_policy(),
        lease_store=run_side_store,
        run_id="r2",
    )
    console_thread.join(timeout=5)

    assert isinstance(result, ReplayHardFailure)
    assert "aborted by operator" in result.error
    assert "not worth continuing" in result.error


def test_operator_fail_reports_a_hard_failure_naming_the_operator(tmp_path: Path) -> None:
    adapter = FlakyAdapter()
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        _wait_for_intervention(console_side_store)
        console_side_store.fail("r3", note="this flow is genuinely broken")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    result = replay_capability(
        _spec(),
        parameters={},
        adapter=adapter,
        policy=_policy(),
        lease_store=run_side_store,
        run_id="r3",
    )
    console_thread.join(timeout=5)

    assert isinstance(result, ReplayHardFailure)
    assert "operator marked failed" in result.error
    assert "this flow is genuinely broken" in result.error


def test_no_lease_store_preserves_the_pre_us4_immediate_hard_failure(tmp_path: Path) -> None:
    """Backward compatibility: every caller from before User Story 4 (no `lease_store`
    supplied) still gets an immediate `ReplayHardFailure`, never a block-forever wait."""
    del tmp_path
    adapter = FlakyAdapter()

    result = replay_capability(_spec(), parameters={}, adapter=adapter, policy=_policy())

    assert isinstance(result, ReplayHardFailure)
    assert result.failed_step_index == 0
    assert "checkpoint not met" in result.error
