"""Per-institution override merging (spec FR-018, User Story 5): patches only target signals
and outcome detections, never step order/parameters/outputs/success condition. No network, no
model access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    OutcomeSignature,
    StepSpec,
)
from cua.artifact.override import InstitutionOverride, OverrideError, apply_override
from cua.surface.protocol import ClickAction, NavigateAction, TargetDescriptor, TargetSignal


def _target(label: str) -> TargetDescriptor:
    return TargetDescriptor(
        label=label,
        signals=[
            TargetSignal(kind="accessible_name", value=label, robustness_rank=0),
            TargetSignal(kind="dom_id", value="x", robustness_rank=1),
        ],
    )


def _spec() -> CapabilitySpec:
    steps = [
        StepSpec(
            index=0,
            action_template=NavigateAction(url="http://x/"),
            checkpoint=Checkpoint(
                description="loaded", condition=CheckpointCondition(kind="text_present", value="x")
            ),
        ),
        StepSpec(
            index=1,
            action_template=ClickAction(target=_target("Search")),
            checkpoint=Checkpoint(
                description="clicked",
                condition=CheckpointCondition(kind="text_present", value="results"),
            ),
        ),
    ]
    return CapabilitySpec(
        name="search-member",
        version=1,
        schema_version="1.0",
        content_hash="h",
        source_application="app",
        source_application_version="1.0",
        goal_description="g",
        steps=steps,
        success_condition=steps[-1].checkpoint,
        known_outcomes=[
            OutcomeSignature(
                code="NO_SUCH_MEMBER",
                description="not found",
                detection=CheckpointCondition(kind="text_present", value="No member found"),
            ),
        ],
        created_at=datetime.now(UTC),
    )


def test_target_override_replaces_only_the_named_steps_signals() -> None:
    spec = _spec()
    override = InstitutionOverride(
        applies_to_name="search-member",
        institution_id="variant_b",
        target_overrides={
            "1": [
                TargetSignal(kind="accessible_name", value="Find Member", robustness_rank=0),
                TargetSignal(kind="dom_id", value="y", robustness_rank=1),
            ]
        },
    )

    patched = apply_override(spec, override)

    patched_click = patched.steps[1].action_template
    assert isinstance(patched_click, ClickAction)
    assert patched_click.target.signals[0].value == "Find Member"
    # Step 0 (not named in the override) is untouched.
    assert patched.steps[0] == spec.steps[0]


def test_outcome_override_replaces_only_the_named_outcomes_detection() -> None:
    spec = _spec()
    override = InstitutionOverride(
        applies_to_name="search-member",
        institution_id="variant_b",
        outcome_overrides={
            "NO_SUCH_MEMBER": CheckpointCondition(
                kind="text_present", value="Member record not located"
            )
        },
    )

    patched = apply_override(spec, override)

    assert patched.known_outcomes[0].detection.value == "Member record not located"


def test_override_never_changes_step_order_parameters_outputs_or_success_condition() -> None:
    spec = _spec()
    override = InstitutionOverride(
        applies_to_name="search-member",
        institution_id="variant_b",
        target_overrides={
            "1": [
                TargetSignal(kind="accessible_name", value="Find Member", robustness_rank=0),
                TargetSignal(kind="dom_id", value="y", robustness_rank=1),
            ]
        },
    )

    patched = apply_override(spec, override)

    assert [s.index for s in patched.steps] == [s.index for s in spec.steps]
    assert patched.input_parameters == spec.input_parameters
    assert patched.outputs == spec.outputs
    assert patched.success_condition == spec.success_condition


def test_override_for_a_different_capability_name_is_rejected() -> None:
    spec = _spec()
    override = InstitutionOverride(
        applies_to_name="some-other-capability", institution_id="variant_b"
    )

    with pytest.raises(OverrideError):
        apply_override(spec, override)


def test_override_naming_an_unknown_step_index_is_rejected() -> None:
    spec = _spec()
    override = InstitutionOverride(
        applies_to_name="search-member",
        institution_id="variant_b",
        target_overrides={"99": [TargetSignal(kind="dom_id", value="y", robustness_rank=0)]},
    )

    with pytest.raises(OverrideError):
        apply_override(spec, override)


def test_override_naming_an_unknown_outcome_code_is_rejected() -> None:
    spec = _spec()
    override = InstitutionOverride(
        applies_to_name="search-member",
        institution_id="variant_b",
        outcome_overrides={"NOT_A_REAL_CODE": CheckpointCondition(kind="text_present", value="x")},
    )

    with pytest.raises(OverrideError):
        apply_override(spec, override)


def test_spec_with_no_matching_override_entries_is_unchanged() -> None:
    spec = _spec()
    override = InstitutionOverride(applies_to_name="search-member", institution_id="variant_b")

    patched = apply_override(spec, override)

    assert patched == spec
