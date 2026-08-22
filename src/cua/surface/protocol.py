"""The perception/action seam (Constitution III).

Every observation the system makes and every action it takes crosses this one narrow
boundary. No automation-library type (Playwright locator, native accessibility handle,
etc.) is ever allowed to escape a `SurfaceAdapter` implementation — callers only ever see
the types defined here. This is what lets `discovery/` and `replay/` stay completely
unaware of which concrete surface (browser, desktop) they are driving.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

TargetSignalKind = Literal[
    "accessible_name",
    "role_and_text",
    "dom_id",
    "frame_relative_position",
    "css_fallback",
]


class BoundingBox(BaseModel):
    """Element bounds from targeted DOM introspection."""

    model_config = ConfigDict(frozen=True)

    x: float
    y: float
    width: float
    height: float


class ObservedElement(BaseModel):
    """One element on screen as perceived through the accessibility-first pipeline."""

    model_config = ConfigDict(frozen=True)

    frame_path: list[str] = Field(default_factory=list)
    role: str
    accessible_name: str | None = None
    bounds: BoundingBox
    attributes: dict[str, str] = Field(default_factory=dict)


class Observation(BaseModel):
    """The full perceived state at one point in a run."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    step_index: int
    url: str
    elements: list[ObservedElement]
    screenshot_ref: str
    state_hash: str
    captured_at: datetime


class TargetSignal(BaseModel):
    """One independent identifying signal for a control."""

    model_config = ConfigDict(frozen=True)

    kind: TargetSignalKind
    value: str
    robustness_rank: int = Field(ge=0)


class TargetDescriptor(BaseModel):
    """A control identified by several independent signals, ranked by robustness."""

    model_config = ConfigDict(frozen=True)

    label: str
    signals: list[TargetSignal] = Field(min_length=2)
    frame_path: list[str] = Field(default_factory=list)


class WaitCondition(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["fixed_delay", "element_present", "element_absent", "url_matches"]
    value: str | float | None = None
    timeout_seconds: float = Field(default=10.0, gt=0)


class ClickAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["click"] = "click"
    target: TargetDescriptor


class TypeAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["type"] = "type"
    target: TargetDescriptor
    value: str


class SelectAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["select"] = "select"
    target: TargetDescriptor
    value: str


class NavigateAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["navigate"] = "navigate"
    url: str


class KeyPressAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["key_press"] = "key_press"
    target: TargetDescriptor | None = None
    value: str


class WaitAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["wait"] = "wait"
    wait_for: WaitCondition


class ReadAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["read"] = "read"
    target: TargetDescriptor


Action = Annotated[
    ClickAction
    | TypeAction
    | SelectAction
    | NavigateAction
    | KeyPressAction
    | WaitAction
    | ReadAction,
    Field(discriminator="kind"),
]
"""The closed, enum-tagged Action union. Every step in every capability artifact, and every
decision the discovery loop makes, is exactly one of these seven variants — never a raw
automation-library call."""


class ActionResult(BaseModel):
    """The outcome of attempting one `Action` against the surface."""

    model_config = ConfigDict(frozen=True)

    action: (
        ClickAction
        | TypeAction
        | SelectAction
        | NavigateAction
        | KeyPressAction
        | WaitAction
        | ReadAction
    ) = Field(discriminator="kind")
    resolved_signal: TargetSignal | None = None
    is_drift: bool = False
    succeeded: bool
    post_observation: Observation
    error: str | None = None


class SurfaceAdapter(Protocol):
    """The one interface `discovery/` and `replay/` are ever allowed to depend on for
    perceiving or acting on a target surface. `run_id` and the current step index are
    adapter-internal state (set at construction / advanced on each call), not parameters —
    callers only ever see `Observation`/`Action`/`ActionResult`, per `data-model.md`."""

    def observe(self) -> Observation:
        """Perceive the current state of the surface."""
        ...

    def act(self, action: Action) -> ActionResult:
        """Perform one action against the surface and report what happened."""
        ...
