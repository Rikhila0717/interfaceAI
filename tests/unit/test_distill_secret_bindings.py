"""Secret-parameter handling in distillation (spec FR-031): a literal value typed during
discovery that the operator declares corresponds to a `secret: true` input parameter is
replaced with a `"{name}"` reference before the artifact is ever saved — it never appears in
the artifact. No network, no model access, no real browser."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from cua.artifact.models import CapabilitySpec, InputParamSpec, ReviewState
from cua.discovery.distill import distill
from cua.discovery.loop import DiscoveryDecision, DiscoveryRun
from cua.evidence.redact import REDACTED, clear_registered_secrets, redact
from cua.surface.protocol import Observation, TargetDescriptor, TargetSignal, TypeAction


class FakeStore:
    def __init__(self) -> None:
        self._specs: dict[tuple[str, int], CapabilitySpec] = {}

    def save(self, spec: CapabilitySpec) -> None:
        self._specs[(spec.name, spec.version)] = spec

    def load(self, name: str, version: int | None = None) -> CapabilitySpec:
        if version is None:
            version = max(v for (n, v) in self._specs if n == name)
        return self._specs[(name, version)]

    def list(self) -> list[CapabilitySpec]:
        return list(self._specs.values())

    def approve(self, name: str, version: int, *, approved_by: str | None = None) -> None:
        spec = self.load(name, version)
        self._specs[(name, version)] = spec.model_copy(
            update={"review_state": ReviewState.APPROVED}
        )

    def next_version(self, name: str) -> int:
        existing = [v for (n, v) in self._specs if n == name]
        return max(existing, default=0) + 1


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


def _password_target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Password field",
        signals=[
            TargetSignal(kind="dom_id", value="password", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="textbox:", robustness_rank=1),
        ],
    )


def _run_with_typed_password() -> DiscoveryRun:
    action = TypeAction(target=_password_target(), value="hunter2")
    decision = DiscoveryDecision(
        step_index=0,
        observation=_observation("http://x/login"),
        chosen_action=action,
        reasoning="entering password",
        expected_postcondition="logged in",
        post_observation=_observation("http://x/home"),
        succeeded=True,
    )
    return DiscoveryRun(
        run_id="r",
        goal="log in",
        target_entry_point="http://x/login",
        decisions=[decision],
        stop_reason="goal_reached",
        finish_summary="logged in",
    )


@pytest.fixture(autouse=True)
def _clean_secret_registry() -> Iterator[None]:
    clear_registered_secrets()
    yield
    clear_registered_secrets()


def test_secret_binding_replaces_the_literal_with_a_parameter_reference() -> None:
    run = _run_with_typed_password()
    store = FakeStore()

    spec = distill(
        run=run,
        name="login",
        source_application="app",
        source_application_version="1.0",
        input_parameters=[
            InputParamSpec(name="password", type="string", secret=True, required=True)
        ],
        parameter_bindings={"password": "hunter2"},
        store=store,
    )

    typed = spec.steps[1].action_template
    assert isinstance(typed, TypeAction)
    assert typed.value == "{password}"


def test_unbound_literal_values_are_left_untouched() -> None:
    run = _run_with_typed_password()
    store = FakeStore()

    spec = distill(
        run=run,
        name="login",
        source_application="app",
        source_application_version="1.0",
        store=store,
    )

    typed = spec.steps[1].action_template
    assert isinstance(typed, TypeAction)
    assert typed.value == "hunter2"


def test_secret_binding_is_registered_for_redaction() -> None:
    run = _run_with_typed_password()
    store = FakeStore()

    distill(
        run=run,
        name="login",
        source_application="app",
        source_application_version="1.0",
        input_parameters=[
            InputParamSpec(name="password", type="string", secret=True, required=True)
        ],
        parameter_bindings={"password": "hunter2"},
        store=store,
    )

    assert redact({"note": "typed hunter2 for login"}) == {"note": f"typed {REDACTED} for login"}
