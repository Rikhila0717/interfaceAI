"""The capability artifact schema — the typed contract a human reviewer and a calling agent
both read (spec FR-006, FR-015). Every field here is part of that contract; nothing here is
a raw model transcript (spec FR-006, R2.8)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cua.surface.protocol import Action, TargetDescriptor

CheckpointConditionKind = Literal[
    "element_present",
    "element_absent",
    "field_value_equals",
    "text_present",
    "url_matches",
]


class CheckpointCondition(BaseModel):
    """A structured, evaluable condition against an `Observation` — never a free-text
    assertion the replay executor has to interpret loosely."""

    model_config = ConfigDict(frozen=True)

    kind: CheckpointConditionKind
    target_label: str | None = None
    signals_ref: str | None = None
    value: str | None = None


class Checkpoint(BaseModel):
    """A per-step or overall success checkpoint (FR-011)."""

    model_config = ConfigDict(frozen=True)

    description: str
    condition: CheckpointCondition


class OutcomeSignature(BaseModel):
    """A named business outcome the flow can legitimately produce (FR-012)."""

    model_config = ConfigDict(frozen=True)

    code: str
    description: str
    detection: CheckpointCondition


class RecoveryPolicy(BaseModel):
    """A bounded, safe-to-apply recovery for a runtime condition (FR-013). `max_attempts`
    is a hard budget — exhausting it becomes a hard failure, never an infinite retry."""

    model_config = ConfigDict(frozen=True)

    trigger: CheckpointCondition
    action: Action
    max_attempts: int = Field(ge=1)
    backoff_seconds: float | None = Field(default=None, ge=0)


class StepSpec(BaseModel):
    """One ordered step in a capability (FR-007)."""

    model_config = ConfigDict(frozen=True)

    index: int = Field(ge=0)
    action_template: Action
    checkpoint: Checkpoint
    human_confirmed_when_recorded: bool = False


class ValidationRule(BaseModel):
    """Validation for a typed input parameter (FR-009)."""

    model_config = ConfigDict(frozen=True)

    pattern: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    enum_values: list[str] | None = None


ParamType = Literal["string", "int", "bool", "enum"]


class InputParamSpec(BaseModel):
    """A typed input parameter a capability accepts per invocation (FR-009)."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: ParamType
    required: bool = True
    validation: ValidationRule | None = None
    secret: bool = False
    description: str = ""


class OutputFieldSpec(BaseModel):
    """A typed output field a capability extracts (FR-010). `source` is where on screen to
    re-read the value from during replay — without it, replay could only ever return the
    stale value observed at discovery time, defeating the point of re-observing live state
    (R3.4). `None` only for outputs that genuinely have no fixed on-screen location (rare;
    added during US2 implementation when this gap was found)."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: ParamType
    description: str = ""
    source: TargetDescriptor | None = None


class ReviewState(StrEnum):
    """An artifact's review state (FR-016). `APPROVED` is reachable only through the
    explicit operator-console/CLI approval action (FR-048) — never automatically."""

    DRAFT = "draft"
    APPROVED = "approved"


class CapabilitySpec(BaseModel):
    """The capability artifact itself (FR-006, FR-014, FR-016, FR-017, FR-018, FR-048,
    FR-049) — typed, serializable, versioned, decoupled from the raw discovery transcript."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: int = Field(ge=1)
    schema_version: str
    content_hash: str
    review_state: ReviewState = ReviewState.DRAFT
    source_application: str
    source_application_version: str
    goal_description: str
    steps: list[StepSpec] = Field(min_length=1)
    input_parameters: list[InputParamSpec] = Field(default_factory=list)
    outputs: list[OutputFieldSpec] = Field(default_factory=list)
    success_condition: Checkpoint
    known_outcomes: list[OutcomeSignature] = Field(default_factory=list)
    recovery_policies: list[RecoveryPolicy] = Field(default_factory=list)
    created_at: datetime
    approved_at: datetime | None = None
    approved_by: str | None = None
