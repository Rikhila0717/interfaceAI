"""Checkpoint-condition distillation (spec FR-011, FR-022): a step's checkpoint must be a real,
content-based signal, not `url_matches(post_action_url)` unconditionally. On a `<frameset>`-based
app the top-level URL never changes at all, so a `url_matches` checkpoint built that way is
trivially always true — live-verified: a `validation_error`-faulted replay reported `success`
even though the confirmation screen never rendered, because every step's checkpoint (and the
overall success condition) was `url_matches` against the one URL that never changes. No network,
no model access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime

from cua.artifact.models import CapabilitySpec, ReviewState
from cua.discovery.distill import distill
from cua.discovery.loop import DiscoveryDecision, DiscoveryRun
from cua.surface.protocol import (
    BoundingBox,
    ClickAction,
    NavigateAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)

_SAME_URL = "http://localhost:8000/"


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


def _element(text: str, *, role: str = "cell") -> ObservedElement:
    return ObservedElement(
        role=role,
        bounds=BoundingBox(x=0, y=0, width=1, height=1),
        attributes={"text": text},
    )


def _observation(url: str, elements: list[ObservedElement] | None = None) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=elements or [],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


def _target(label: str) -> TargetDescriptor:
    return TargetDescriptor(
        label=label,
        signals=[
            TargetSignal(kind="accessible_name", value=label, robustness_rank=0),
            TargetSignal(kind="role_and_text", value="button:", robustness_rank=1),
        ],
    )


def _distill_single_decision(decision: DiscoveryDecision) -> CapabilitySpec:
    run = DiscoveryRun(
        run_id="r",
        goal="goal",
        target_entry_point=_SAME_URL,
        decisions=[decision],
        stop_reason="goal_reached",
        finish_summary="done",
    )
    return distill(
        run=run,
        name="cap",
        source_application="app",
        source_application_version="1.0",
        store=FakeStore(),
    )


def test_type_action_checkpoint_verifies_the_typed_field_value() -> None:
    decision = DiscoveryDecision(
        step_index=0,
        observation=_observation(_SAME_URL),
        chosen_action=TypeAction(target=_target("member id"), value="12345"),
        reasoning="typing member id",
        expected_postcondition="field contains 12345",
        post_observation=_observation(_SAME_URL),
        succeeded=True,
    )
    spec = _distill_single_decision(decision)

    condition = spec.steps[1].checkpoint.condition
    assert condition.kind == "field_value_equals"
    assert condition.value == "12345"


def test_navigate_action_checkpoint_uses_the_post_action_url() -> None:
    decision = DiscoveryDecision(
        step_index=0,
        observation=_observation("http://x/start"),
        chosen_action=NavigateAction(url="http://x/next"),
        reasoning="navigating",
        expected_postcondition="on next page",
        post_observation=_observation("http://x/next"),
        succeeded=True,
    )
    spec = _distill_single_decision(decision)

    condition = spec.steps[1].checkpoint.condition
    assert condition.kind == "url_matches"
    assert condition.value == "http://x/next"


def test_click_action_on_a_frameset_app_checkpoints_on_new_content_not_the_unchanged_url() -> None:
    """The regression case: same URL before and after (a `<frameset>` app never changes its
    top-level URL), but genuinely new content appeared. The checkpoint must key off that new
    content, not a `url_matches` that would be trivially true against `_SAME_URL` regardless
    of whether the click actually did anything."""
    before = _observation(_SAME_URL, [_element("Open New Sub-Account")])
    after = _observation(
        _SAME_URL,
        [_element("Open New Sub-Account"), _element("Sub-Account Confirmed")],
    )
    decision = DiscoveryDecision(
        step_index=0,
        observation=before,
        chosen_action=ClickAction(target=_target("Submit")),
        reasoning="submitting the form",
        expected_postcondition="confirmation screen appears",
        post_observation=after,
        succeeded=True,
    )
    spec = _distill_single_decision(decision)

    condition = spec.steps[1].checkpoint.condition
    assert condition.kind == "text_present"
    assert condition.value == "Sub-Account Confirmed"

    success_condition = spec.success_condition.condition
    assert success_condition.kind == "text_present"
    assert success_condition.value == "Sub-Account Confirmed"


def test_click_action_with_no_new_content_falls_back_to_url_matches() -> None:
    same = _observation(_SAME_URL, [_element("unchanged")])
    decision = DiscoveryDecision(
        step_index=0,
        observation=same,
        chosen_action=ClickAction(target=_target("Refresh")),
        reasoning="clicking refresh",
        expected_postcondition="page refreshed",
        post_observation=same,
        succeeded=True,
    )
    spec = _distill_single_decision(decision)

    condition = spec.steps[1].checkpoint.condition
    assert condition.kind == "url_matches"
    assert condition.value == _SAME_URL
