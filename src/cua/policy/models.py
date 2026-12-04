"""Policy types: the allowlist configuration and the decision `authorize()` returns
(spec FR-027, FR-028)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cua.surface.protocol import Action

ActionKind = Literal["click", "type", "select", "navigate", "key_press", "wait", "read"]
RiskClass = Literal["safe_reversible", "risky_irreversible"]

ALL_ACTION_KINDS: list[ActionKind] = [
    "click",
    "type",
    "select",
    "navigate",
    "key_press",
    "wait",
    "read",
]


def _all_action_kinds() -> list[ActionKind]:
    return list(ALL_ACTION_KINDS)


class AllowlistEntry(BaseModel):
    """One allowlist rule: a destination pattern plus which action kinds are permitted
    there. `url_pattern` is matched against the observation/action's URL as a prefix or
    fnmatch-style glob (see `policy/engine.py`)."""

    model_config = ConfigDict(frozen=True)

    url_pattern: str
    allowed_actions: list[ActionKind] = Field(default_factory=_all_action_kinds)


class AllowlistConfig(BaseModel):
    """The full, explicit, configurable allowlist (spec FR-027). An action whose
    destination matches no entry — or whose kind is not in a matching entry's
    `allowed_actions` — is refused."""

    model_config = ConfigDict(frozen=True)

    entries: list[AllowlistEntry] = Field(default_factory=list)


class PolicyDecision(BaseModel):
    """The result of authorizing one candidate action (spec FR-027, FR-028)."""

    model_config = ConfigDict(frozen=True)

    action: Action
    allowed: bool
    risk_class: RiskClass
    reason: str
