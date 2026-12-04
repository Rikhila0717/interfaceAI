"""Escalation and control-transfer types (spec FR-034–FR-041, R6.1–R6.7). `data-model.md`
defines exactly two entities here — `InterventionRequest` and `ControlLease` — plus a note
that "the surface adapter's action methods check `ControlLease.holder`... this is the
enforcement point, not merely a status field." `ControlLease.session_id` identifies the live
browsing session being handed off; no separate `Session` model is defined in data-model.md,
so none is invented here (Constitution XI: derived docs trace to the data model, not add to
it)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from cua.surface.protocol import Observation

InterventionReason = Literal[
    "no_progress", "unrecoverable_condition", "risky_step_needs_confirmation"
]
ControlHolder = Literal["agent", "human"]


class InterventionRequest(BaseModel):
    """Raised when discovery or replay cannot safely continue on its own (spec FR-034,
    FR-035) — carries everything a human needs to act on it without re-deriving context."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    capability_name_or_goal: str
    step_index: int
    observation: Observation
    reason: InterventionReason
    reason_detail: str
    raised_at: datetime


class ControlLease(BaseModel):
    """Exactly one party — `"agent"` or `"human"` — holds control of a session at any time
    (spec FR-037). `PlaywrightAdapter.act()` is the enforcement point (spec data-model.md);
    this model is the state, not the check itself."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    holder: ControlHolder
    acquired_at: datetime
    human_note: str | None = None
    pre_handoff_observation_ref: str | None = None
    post_handoff_observation_ref: str | None = None


__all__ = ["ControlHolder", "ControlLease", "InterventionReason", "InterventionRequest"]
