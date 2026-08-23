"""Unattended-risky-step refusal in replay (spec FR-030): a `risky_irreversible` step may
run unattended only if it was human-confirmed when recorded AND the artifact is approved;
otherwise replay MUST refuse. Tested against a fake `SurfaceAdapter` — no network, no model
access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    ReviewState,
    StepSpec,
)
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ReplayHardFailure, ReplaySuccess, replay_capability
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"

_SUBMIT_BUTTON = ObservedElement(
    role="button",
    accessible_name="Submit",
    bounds=BoundingBox(x=0, y=0, width=10, height=10),
    attributes={"id": "submitBtn"},
)


def _observation(url: str) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=[_SUBMIT_BUTTON],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


class FakeAdapter:
    def __init__(self) -> None:
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        return _observation(f"{BASE_URL}confirm")

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(
            action=action, succeeded=True, post_observation=_observation(f"{BASE_URL}confirm")
        )


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def _risky_spec(*, human_confirmed: bool, review_state: ReviewState) -> CapabilitySpec:
    submit_target = TargetDescriptor(
        label="Submit",
        signals=[
            TargetSignal(kind="accessible_name", value="Submit", robustness_rank=0),
            TargetSignal(kind="dom_id", value="submitBtn", robustness_rank=1),
        ],
    )
    step = StepSpec(
        index=0,
        action_template=ClickAction(target=submit_target),
        checkpoint=Checkpoint(
            description="confirmation shown",
            condition=CheckpointCondition(kind="url_matches", value="/confirm"),
        ),
        human_confirmed_when_recorded=human_confirmed,
    )
    return CapabilitySpec(
        name="open-sub-account",
        version=1,
        schema_version="1.0",
        content_hash="h",
        review_state=review_state,
        source_application="app",
        source_application_version="1.0",
        goal_description="g",
        steps=[step],
        success_condition=step.checkpoint,
        created_at=datetime.now(UTC),
    )


def test_unconfirmed_risky_step_is_refused_even_on_an_approved_artifact() -> None:
    spec = _risky_spec(human_confirmed=False, review_state=ReviewState.APPROVED)
    adapter = FakeAdapter()

    result = replay_capability(spec, parameters={}, adapter=adapter, policy=_policy())

    assert isinstance(result, ReplayHardFailure)
    assert "risky" in result.error
    assert adapter.acted == []


def test_confirmed_risky_step_is_refused_on_a_draft_artifact() -> None:
    spec = _risky_spec(human_confirmed=True, review_state=ReviewState.DRAFT)
    adapter = FakeAdapter()

    result = replay_capability(spec, parameters={}, adapter=adapter, policy=_policy())

    assert isinstance(result, ReplayHardFailure)
    assert adapter.acted == []


def test_confirmed_risky_step_on_an_approved_artifact_runs() -> None:
    spec = _risky_spec(human_confirmed=True, review_state=ReviewState.APPROVED)
    adapter = FakeAdapter()

    result = replay_capability(spec, parameters={}, adapter=adapter, policy=_policy())

    assert isinstance(result, ReplaySuccess)
    assert len(adapter.acted) == 1
