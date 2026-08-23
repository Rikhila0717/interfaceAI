"""Per-institution override layer (spec FR-018, User Story 5): patches individual control
targets or business-outcome definitions for a given artifact without requiring the
underlying flow to be re-recorded. `apply_override()` is the sole path that merges an
override onto a `CapabilitySpec` — it patches exactly `steps[*].action_template.target.
signals` and `known_outcomes[*].detection.`; step order, `input_parameters`, `outputs`, and
`success_condition` are left untouched (spec: "with no change to the originally recorded
flow"). This is what proves the surface/artifact seam holds across institutions running the
same vendor product with different branding (R7.2) — one recorded flow, safely specialized,
never re-recorded."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from cua.artifact.models import CapabilitySpec, CheckpointCondition, StepSpec
from cua.surface.protocol import (
    Action,
    ClickAction,
    KeyPressAction,
    ReadAction,
    SelectAction,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)


class InstitutionOverride(BaseModel):
    """(spec data-model.md, FR-018) `target_overrides` is keyed by `str(StepSpec.index)`;
    `outcome_overrides` is keyed by `OutcomeSignature.code`."""

    model_config = ConfigDict(frozen=True)

    applies_to_name: str
    institution_id: str
    target_overrides: dict[str, list[TargetSignal]] = Field(default_factory=dict)
    outcome_overrides: dict[str, CheckpointCondition] = Field(default_factory=dict)


class OverrideError(Exception):
    """The override does not apply cleanly to the given spec — e.g. it names a step with no
    target, or a `CapabilitySpec.name` mismatch. Raised rather than silently ignored, since a
    stale/misapplied override could otherwise fail confusingly deep inside replay instead of
    at the point it was requested."""


def _target_of(action: Action) -> TargetDescriptor | None:
    if isinstance(action, ClickAction | TypeAction | SelectAction | ReadAction | KeyPressAction):
        return action.target
    return None


def _with_target(action: Action, target: TargetDescriptor) -> Action:
    if isinstance(action, ClickAction | TypeAction | SelectAction | ReadAction | KeyPressAction):
        return action.model_copy(update={"target": target})
    raise OverrideError(f"{action.kind!r} action has no target to override")


def _apply_target_override(step: StepSpec, signals: list[TargetSignal]) -> StepSpec:
    target = _target_of(step.action_template)
    if target is None:
        raise OverrideError(
            f"step {step.index}: override supplies replacement signals but this step's "
            f"{step.action_template.kind!r} action has no target"
        )
    new_target = target.model_copy(update={"signals": signals})
    new_action = _with_target(step.action_template, new_target)
    return step.model_copy(update={"action_template": new_action})


def apply_override(spec: CapabilitySpec, override: InstitutionOverride) -> CapabilitySpec:
    """Merge `override` onto `spec`, returning a new `CapabilitySpec` — `spec` itself is
    never mutated (every model here is frozen). Raises `OverrideError` if `override` does not
    apply to `spec.name`, or names a step/outcome that does not exist."""
    if override.applies_to_name != spec.name:
        raise OverrideError(f"override applies to {override.applies_to_name!r}, not {spec.name!r}")

    step_indices = {step.index for step in spec.steps}
    unknown_steps = set(override.target_overrides) - {str(i) for i in step_indices}
    if unknown_steps:
        raise OverrideError(f"override names unknown step index(es): {sorted(unknown_steps)}")

    outcome_codes = {outcome.code for outcome in spec.known_outcomes}
    unknown_outcomes = set(override.outcome_overrides) - outcome_codes
    if unknown_outcomes:
        raise OverrideError(f"override names unknown outcome code(s): {sorted(unknown_outcomes)}")

    new_steps = [
        _apply_target_override(step, override.target_overrides[str(step.index)])
        if str(step.index) in override.target_overrides
        else step
        for step in spec.steps
    ]
    new_outcomes = [
        outcome.model_copy(update={"detection": override.outcome_overrides[outcome.code]})
        if outcome.code in override.outcome_overrides
        else outcome
        for outcome in spec.known_outcomes
    ]

    return spec.model_copy(update={"steps": new_steps, "known_outcomes": new_outcomes})


def load_override(path: Path) -> InstitutionOverride:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return InstitutionOverride.model_validate(raw)


def find_override(
    capabilities_dir: Path, *, name: str, institution_id: str
) -> InstitutionOverride | None:
    """The filesystem convention for where an override lives: colocated with the capability
    it patches, `capabilities/<name>/overrides/<institution_id>.yaml` — mirroring
    `FilesystemArtifactStore`'s own `capabilities/<name>/vN.yaml` layout. `None` (not an
    error) if no override is registered for this institution — replay then proceeds
    natively, which is exactly what the first-recorded institution needs."""
    path = capabilities_dir / name / "overrides" / f"{institution_id}.yaml"
    if not path.is_file():
        return None
    return load_override(path)


__all__ = [
    "InstitutionOverride",
    "OverrideError",
    "apply_override",
    "find_override",
    "load_override",
]
