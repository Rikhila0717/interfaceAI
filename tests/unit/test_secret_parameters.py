"""Secret-parameter handling in replay (spec FR-031): a `secret: true` `InputParamSpec`'s
supplied value is a symbolic environment-variable reference, never the literal secret; the
resolved literal is typed live but never appears in evidence. Tested against a fake
`SurfaceAdapter` — no network, no model access, no real browser."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    InputParamSpec,
    StepSpec,
)
from cua.evidence.redact import REDACTED, clear_registered_secrets, redact
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ParameterValidationError, ReplaySuccess, replay_capability
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)

BASE_URL = "http://localhost:8000/"

_PASSWORD_FIELD = ObservedElement(
    role="textbox",
    accessible_name=None,
    bounds=BoundingBox(x=0, y=0, width=10, height=10),
    attributes={"id": "password"},
)


class FakeAdapter:
    def __init__(self) -> None:
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        return Observation(
            run_id="r",
            step_index=0,
            url=f"{BASE_URL}login",
            elements=[_PASSWORD_FIELD],
            screenshot_ref="",
            state_hash="h",
            captured_at=datetime.now(UTC),
        )

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def _password_spec() -> CapabilitySpec:
    password_target = TargetDescriptor(
        label="Password field",
        signals=[
            TargetSignal(kind="dom_id", value="password", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="textbox:", robustness_rank=1),
        ],
    )
    step = StepSpec(
        index=0,
        action_template=TypeAction(target=password_target, value="{password}"),
        checkpoint=Checkpoint(
            description="password entered",
            condition=CheckpointCondition(kind="url_matches", value="/login"),
        ),
    )
    return CapabilitySpec(
        name="login",
        version=1,
        schema_version="1.0",
        content_hash="h",
        source_application="app",
        source_application_version="1.0",
        goal_description="g",
        steps=[step],
        input_parameters=[
            InputParamSpec(name="password", type="string", secret=True, required=True)
        ],
        success_condition=step.checkpoint,
        created_at=datetime.now(UTC),
    )


@pytest.fixture(autouse=True)
def _clean_secret_registry() -> Iterator[None]:
    clear_registered_secrets()
    yield
    clear_registered_secrets()


def test_secret_parameter_value_is_resolved_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUA_TEST_PASSWORD", "hunter2")
    spec = _password_spec()
    adapter = FakeAdapter()

    result = replay_capability(
        spec,
        parameters={"password": "CUA_TEST_PASSWORD"},
        adapter=adapter,
        policy=_policy(),
    )

    assert isinstance(result, ReplaySuccess)
    assert len(adapter.acted) == 1
    typed = adapter.acted[0]
    assert isinstance(typed, TypeAction)
    # The resolved secret was actually typed — not the env-var name, not the placeholder.
    assert typed.value == "hunter2"


def test_secret_parameter_value_is_redacted_from_evidence_after_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CUA_TEST_PASSWORD", "hunter2")
    spec = _password_spec()
    adapter = FakeAdapter()

    replay_capability(
        spec,
        parameters={"password": "CUA_TEST_PASSWORD"},
        adapter=adapter,
        policy=_policy(),
    )

    assert redact({"note": "the password was hunter2 today"}) == {
        "note": f"the password was {REDACTED} today"
    }


def test_missing_environment_variable_for_a_secret_parameter_is_a_validation_error() -> None:
    spec = _password_spec()
    adapter = FakeAdapter()

    with pytest.raises(ParameterValidationError):
        replay_capability(
            spec,
            parameters={"password": "CUA_TEST_PASSWORD_NOT_SET"},
            adapter=adapter,
            policy=_policy(),
        )

    assert adapter.acted == []
