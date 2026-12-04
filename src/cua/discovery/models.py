"""`DiscoveryDecision`/`DiscoveryRun`/`StopReason` — extracted from `discovery/loop.py` so
`discovery/checkpoint.py` (spec EXT-5b) can depend on `DiscoveryDecision` without a circular
import (`loop.py` needs `checkpoint.py`'s `DiscoveryCheckpoint`/`save_checkpoint`/
`load_checkpoint`, and `checkpoint.py` needs `DiscoveryDecision`). `loop.py` re-exports all
three unchanged, so every existing `from cua.discovery.loop import ...` caller is unaffected."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cua.discovery.llm_client import DEFAULT_MODEL
from cua.policy.models import RiskClass
from cua.surface.protocol import Action, Observation, TargetDescriptor

StopReason = Literal[
    "goal_reached",
    "step_budget",
    "timeout",
    "dead_end",
    "policy_refused",
    "human_aborted",
    "surface_unavailable",
    "llm_unavailable",
]
"""`policy_refused` covers two related-but-distinct root causes (both mean "this action must
not be performed without further authorization"): the model's chosen action failed
`authorize()` (e.g. outside the allowlist), or the action was classified `risky_irreversible`
(spec FR-028) and a human declined — or was unavailable — to confirm it (spec FR-029) via the
synchronous CLI confirmation prompt. `dead_end` genuinely raises an `InterventionRequest` when
`lease_store` is supplied (spec FR-034, User Story 4) rather than merely stopping — a human
resuming clears the dead-end window and the loop continues; `human_aborted` is that escalation
ending with the operator choosing to stop cleanly (spec contracts/operator-console.md); a
human choosing "fail" instead surfaces as the *original* `dead_end` stop reason, since that
was the true cause — "fail" doesn't invent a new one, it just declines to keep trying.
`surface_unavailable` means the adapter raised `SurfaceUnavailableError` — the surface itself
(e.g. a headed browser) is gone, not just a failed action or a stuck-but-live page. Found live
after a `dead_end` intervention sat unresolved long enough for the browser to become
unreachable on resume; previously this crashed the whole process with an uncaught Playwright
exception instead of a clean, typed stop. `llm_unavailable` means `llm_client.decide()` raised
`LLMUnavailableError` — the LLM provider itself is unreachable after every retry, not an
ordinary decision-parsing bug. Found live: a Groq fallback exhausting its retries against a
rate-limited account used to crash the process with an uncaught `groq.RateLimitError`."""


class DiscoveryDecision(BaseModel):
    """One recorded model decision (spec FR-005). Carries both the pre-action observation
    the model decided from and the post-action observation (from `ActionResult`) — the
    latter is what `discovery/distill.py` uses to build a meaningful checkpoint; a
    checkpoint built from the pre-action state would be tautologically always-true."""

    model_config = ConfigDict(frozen=True)

    step_index: int
    observation: Observation
    chosen_action: Action
    reasoning: str
    expected_postcondition: str
    post_observation: Observation
    succeeded: bool
    risk_class: RiskClass = "safe_reversible"
    human_confirmed: bool = False
    """Whether a human explicitly confirmed this action before it ran — always `False` for a
    `safe_reversible` action (no confirmation is required or sought). `distill.py` copies
    this into `StepSpec.human_confirmed_when_recorded` (spec FR-030), so a risky step baked
    into an artifact accurately reflects whether it was really confirmed at recording time."""
    provider: str = "gemini"
    """Which `DiscoveryLLM` implementation produced this decision — beyond-assignment-scope
    LLM-provider-fallback addition (see research.md, data-model.md), copied straight from
    `turn.provider` below. Always `"gemini"` until `GROQ_API_KEY` is set and a fallback
    actually occurs."""
    model: str = DEFAULT_MODEL


class DiscoveryRun(BaseModel):
    """The full record of one discovery attempt."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    goal: str
    target_entry_point: str
    decisions: list[DiscoveryDecision] = Field(default_factory=list)
    stop_reason: StopReason
    finish_summary: str | None = None
    declared_output_sources: dict[str, TargetDescriptor] = Field(default_factory=dict)
    declared_output_values: dict[str, str] = Field(default_factory=dict)
    redacted_field_count: int = 0
    """Number of `text`/`value`/`accessible_name` fields scrubbed from the model-bound
    element inventory across this run (spec FR-029/FR-031, EXT-2). Counts only this
    invocation's segment — a resumed run starts this back at 0 rather than restoring a prior
    segment's count from the checkpoint, since `DiscoveryCheckpoint` does not carry it
    (data-model.md); a declared, minor imprecision on a resumed run's total, not a dropped
    requirement (every run still reports its own count)."""


__all__ = ["DiscoveryDecision", "DiscoveryRun", "StopReason"]
