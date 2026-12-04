"""Per-institution override layer (spec FR-018, User Story 5): patches individual control
targets or business-outcome definitions for a given artifact without requiring the
underlying flow to be re-recorded. `apply_override()` is the sole path that merges an
override onto a `CapabilitySpec`. Step order, `input_parameters`, and `outputs` are always
left untouched; `steps[*].action_template.target.signals` and `known_outcomes[*].detection`
are FR-018's originally specified patch points.

`checkpoint_overrides`/`success_condition_override` are a deliberate, documented extension
beyond FR-018's literal text ("control targets or business-outcome definitions"), added once
`discovery/distill.py` started building real, content-based checkpoints (see `/REPORT.md`
Cuts: "RESOLVED — per-step checkpoints..."). Before that fix, every checkpoint was
`url_matches` against a `<frameset>` URL that never changes, so it was accidentally
institution-agnostic and needed no override. A real, content-based checkpoint is exactly as
institution-specific as an outcome's `text_present` detection — the same free-text-matching
gap FR-018 already carves an override out for with `outcome_overrides` — so this extension
patches the same gap at the per-step/overall-success level instead of leaving it as a second,
narrower blind spot. `/REPORT.md` Heterogeneity & multi-tenant records the reasoning and a
live-verified example (`capabilities/lookup-member-balance/overrides/variant_b.yaml`).

This is what proves the surface/artifact seam holds across institutions running the same
vendor product with different branding (R7.2) — one recorded flow, safely specialized, never
re-recorded."""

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
    """(spec data-model.md, FR-018) `target_overrides` and `checkpoint_overrides` are both
    keyed by `str(StepSpec.index)`; `outcome_overrides` is keyed by `OutcomeSignature.code`.
    `success_condition_override`, if set, replaces `CapabilitySpec.success_condition.condition`
    wholesale — there is only one per artifact, so no key is needed."""

    model_config = ConfigDict(frozen=True)

    applies_to_name: str
    institution_id: str
    target_overrides: dict[str, list[TargetSignal]] = Field(default_factory=dict)
    outcome_overrides: dict[str, CheckpointCondition] = Field(default_factory=dict)
    checkpoint_overrides: dict[str, CheckpointCondition] = Field(default_factory=dict)
    success_condition_override: CheckpointCondition | None = None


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


def _apply_checkpoint_override(step: StepSpec, condition: CheckpointCondition) -> StepSpec:
    return step.model_copy(
        update={"checkpoint": step.checkpoint.model_copy(update={"condition": condition})}
    )


def _patch_step(step: StepSpec, override: InstitutionOverride) -> StepSpec:
    key = str(step.index)
    if key in override.target_overrides:
        step = _apply_target_override(step, override.target_overrides[key])
    if key in override.checkpoint_overrides:
        step = _apply_checkpoint_override(step, override.checkpoint_overrides[key])
    return step


def apply_override(spec: CapabilitySpec, override: InstitutionOverride) -> CapabilitySpec:
    """Merge `override` onto `spec`, returning a new `CapabilitySpec` — `spec` itself is
    never mutated (every model here is frozen). Raises `OverrideError` if `override` does not
    apply to `spec.name`, or names a step/outcome that does not exist."""
    if override.applies_to_name != spec.name:
        raise OverrideError(f"override applies to {override.applies_to_name!r}, not {spec.name!r}")

    step_index_keys = {str(step.index) for step in spec.steps}
    unknown_steps = (
        set(override.target_overrides) | set(override.checkpoint_overrides)
    ) - step_index_keys
    if unknown_steps:
        raise OverrideError(f"override names unknown step index(es): {sorted(unknown_steps)}")

    outcome_codes = {outcome.code for outcome in spec.known_outcomes}
    unknown_outcomes = set(override.outcome_overrides) - outcome_codes
    if unknown_outcomes:
        raise OverrideError(f"override names unknown outcome code(s): {sorted(unknown_outcomes)}")

    new_steps = [_patch_step(step, override) for step in spec.steps]
    new_outcomes = [
        outcome.model_copy(update={"detection": override.outcome_overrides[outcome.code]})
        if outcome.code in override.outcome_overrides
        else outcome
        for outcome in spec.known_outcomes
    ]
    new_success_condition = (
        spec.success_condition.model_copy(update={"condition": override.success_condition_override})
        if override.success_condition_override is not None
        else spec.success_condition
    )

    return spec.model_copy(
        update={
            "steps": new_steps,
            "known_outcomes": new_outcomes,
            "success_condition": new_success_condition,
        }
    )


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
