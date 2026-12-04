"""`SurfaceUnavailableError` handling in `replay_capability()`. Found live during a manual
final-validation pass: a replay's `observe()` immediately after a successful navigate returned
`url="about:blank"`, zero elements, no exception anywhere — a crashed Chromium renderer
(`Page.is_closed()` stays `False` on a crash; only the `crash` event actually reveals it, see
`PlaywrightAdapter.__init__`). Before this fix, `replay/executor.py` had no handling anywhere
for `SurfaceUnavailableError`, so detecting the crash would have turned a silently-wrong
success/escalation into an uncaught exception crashing the whole `cua replay` process —
violating `replay_capability()`'s own documented contract that a runtime condition is never
left an unclassified exception (R3.6, R3.7, R3.8). Tested against a fake `SurfaceAdapter` — no
network, no model access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime

from cua.artifact.models import CapabilitySpec, Checkpoint, CheckpointCondition, StepSpec
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ReplayHardFailure, ReplaySuccess, replay_capability
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    SurfaceUnavailableError,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"

_SEARCH_BUTTON = ObservedElement(
    role="button",
    accessible_name="Search",
    bounds=BoundingBox(x=0, y=0, width=10, height=10),
    attributes={"id": "searchBtn"},
)


def _observation(url: str = BASE_URL) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=[_SEARCH_BUTTON],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


def _click_target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Search",
        signals=[
            TargetSignal(kind="accessible_name", value="Search", robustness_rank=0),
            TargetSignal(kind="dom_id", value="searchBtn", robustness_rank=1),
        ],
    )


def _spec() -> CapabilitySpec:
    step = StepSpec(
        index=0,
        action_template=ClickAction(target=_click_target()),
        checkpoint=Checkpoint(
            description="results shown",
            condition=CheckpointCondition(kind="url_matches", value=BASE_URL),
        ),
    )
    return CapabilitySpec(
        name="search-member",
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
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


class DeadOnArrivalAdapter:
    """Every `observe()` call raises immediately — simulating a surface that was already
    gone before the first step ever ran."""

    def observe(self) -> Observation:
        raise SurfaceUnavailableError("Page is closed before any observation was made.")

    def act(self, action: Action) -> ActionResult:
        raise AssertionError("act() should never be reached — observe() fails first")


class CrashesAfterTheStepAdapter:
    """The single recorded step executes and its checkpoint passes normally, then the
    surface dies before the overall success-condition check can re-observe — exactly the
    live incident: a page that just loaded real content going blank moments later with no
    action in between."""

    def __init__(self) -> None:
        self._observe_count = 0
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        self._observe_count += 1
        if self._observe_count <= 1:  # execute_step()'s pre-action observe, for target resolution
            return _observation()
        # Crashes on the very next observe() — the overall success-condition re-check that
        # follows a successfully-executed step, exactly where the live incident happened.
        raise SurfaceUnavailableError("Page has crashed — its renderer is gone.")

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=_observation())


def test_surface_unavailable_on_the_very_first_observe_is_a_clean_hard_failure() -> None:
    result = replay_capability(
        _spec(), parameters={}, adapter=DeadOnArrivalAdapter(), policy=_policy()
    )

    assert isinstance(result, ReplayHardFailure)
    assert "surface unavailable" in result.error


def test_surface_crash_after_a_successful_step_is_a_clean_hard_failure_not_a_false_success() -> (
    None
):
    adapter = CrashesAfterTheStepAdapter()

    result = replay_capability(_spec(), parameters={}, adapter=adapter, policy=_policy())

    assert isinstance(result, ReplayHardFailure)
    assert "surface unavailable" in result.error
    assert not isinstance(result, ReplaySuccess)
    # The recorded step really did run — the crash happened afterward, during the overall
    # success-condition re-check, not because the step itself was skipped.
    assert len(adapter.acted) == 1
