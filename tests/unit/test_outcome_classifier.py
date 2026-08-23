"""Load-bearing test (Constitution Principle VII): outcome/recovery/hard-failure
classification (spec FR-024, FR-025). Tested against a fake `SurfaceAdapter` — no network,
no model access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    OutcomeSignature,
    RecoveryPolicy,
    StepSpec,
)
from cua.replay.classify import classify
from cua.surface.protocol import (
    Action,
    ActionResult,
    NavigateAction,
    Observation,
    WaitAction,
    WaitCondition,
)


class FakeAdapter:
    """A fake `SurfaceAdapter` — no browser, no network — recording every `act()` call so
    tests can assert a recovery action was actually performed."""

    def __init__(self, observation: Observation) -> None:
        self._observation = observation
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        return self._observation

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self._observation)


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


def _spec(**overrides: object) -> CapabilitySpec:
    step = StepSpec(
        index=0,
        action_template=NavigateAction(url="http://x/"),
        checkpoint=Checkpoint(
            description="d", condition=CheckpointCondition(kind="url_matches", value="x")
        ),
    )
    defaults: dict[str, object] = dict(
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
    defaults.update(overrides)
    return CapabilitySpec(**defaults)  # type: ignore[arg-type]


def test_known_outcome_is_reported_as_business_outcome_not_a_failure() -> None:
    spec = _spec(
        known_outcomes=[
            OutcomeSignature(
                code="MEMBER_NOT_FOUND",
                description="not found page",
                detection=CheckpointCondition(kind="url_matches", value="not-found"),
            )
        ]
    )
    observation = _observation("http://x/not-found")
    adapter = FakeAdapter(observation)

    result = classify(spec, observation, adapter=adapter, recovery_attempts_used=0)

    assert result.kind == "business_outcome"
    assert result.outcome is not None
    assert result.outcome.code == "MEMBER_NOT_FOUND"
    assert adapter.acted == []  # no recovery action performed for a business outcome


def test_recovery_policy_match_performs_the_action_and_reports_recovered() -> None:
    spec = _spec(
        recovery_policies=[
            RecoveryPolicy(
                trigger=CheckpointCondition(kind="url_matches", value="interstitial"),
                action=WaitAction(wait_for=WaitCondition(kind="fixed_delay", timeout_seconds=1)),
                max_attempts=2,
            )
        ]
    )
    observation = _observation("http://x/interstitial")
    adapter = FakeAdapter(observation)

    result = classify(spec, observation, adapter=adapter, recovery_attempts_used=0)

    assert result.kind == "recovered"
    assert len(adapter.acted) == 1
    assert adapter.acted[0].kind == "wait"


def test_recovery_policy_exhausted_after_max_attempts_does_not_act_again() -> None:
    spec = _spec(
        recovery_policies=[
            RecoveryPolicy(
                trigger=CheckpointCondition(kind="url_matches", value="interstitial"),
                action=WaitAction(wait_for=WaitCondition(kind="fixed_delay", timeout_seconds=1)),
                max_attempts=2,
            )
        ]
    )
    observation = _observation("http://x/interstitial")
    adapter = FakeAdapter(observation)

    result = classify(spec, observation, adapter=adapter, recovery_attempts_used=2)

    assert result.kind == "recovery_exhausted"
    assert adapter.acted == []  # budget exhausted — must not act again


def test_unmatched_state_is_unclassified() -> None:
    spec = _spec()
    observation = _observation("http://x/somewhere-unexpected")
    adapter = FakeAdapter(observation)

    result = classify(spec, observation, adapter=adapter, recovery_attempts_used=0)

    assert result.kind == "unclassified"
    assert result.outcome is None
    assert adapter.acted == []


def test_business_outcome_takes_priority_over_a_matching_recovery_policy() -> None:
    """If both a known outcome and a recovery policy would match the same state, the
    business outcome wins — it's the caller's intended answer, not something to paper over
    with a retry."""
    spec = _spec(
        known_outcomes=[
            OutcomeSignature(
                code="EXPIRED",
                description="expired",
                detection=CheckpointCondition(kind="url_matches", value="expired"),
            )
        ],
        recovery_policies=[
            RecoveryPolicy(
                trigger=CheckpointCondition(kind="url_matches", value="expired"),
                action=WaitAction(wait_for=WaitCondition(kind="fixed_delay", timeout_seconds=1)),
                max_attempts=2,
            )
        ],
    )
    observation = _observation("http://x/expired")
    adapter = FakeAdapter(observation)

    result = classify(spec, observation, adapter=adapter, recovery_attempts_used=0)

    assert result.kind == "business_outcome"
    assert adapter.acted == []
