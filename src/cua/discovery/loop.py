"""The observe → decide → act discovery loop (spec FR-002, FR-003, FR-005). Every action is
routed through `authorize()` — the same choke point `replay/` will use — and every decision
(action, stated reasoning, expected postcondition) is recorded via the evidence writer.
Stops on goal-reached / step-budget / timeout / dead-end / policy-refused."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cua.control.lease import LeaseStore
from cua.control.models import InterventionRequest
from cua.discovery.llm_client import DEFAULT_MODEL, DiscoveryLLM, FinishDecision
from cua.evidence.writer import EvidenceWriter
from cua.policy.engine import authorize
from cua.policy.models import AllowlistConfig, RiskClass
from cua.policy.risk import classify_risk
from cua.surface.protocol import (
    Action,
    NavigateAction,
    Observation,
    SurfaceAdapter,
    TargetDescriptor,
)

StopReason = Literal[
    "goal_reached", "step_budget", "timeout", "dead_end", "policy_refused", "human_aborted"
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
was the true cause — "fail" doesn't invent a new one, it just declines to keep trying."""

DEFAULT_MAX_STEPS = 40
DEFAULT_TIMEOUT_SECONDS = 300.0
DEAD_END_WINDOW = 5

ConfirmRiskyAction = Callable[[Action, RiskClass], bool]


def _default_confirm_risky_action(action: Action, risk_class: RiskClass) -> bool:
    """No confirmation mechanism was supplied — conservative default: refuse (spec FR-029:
    a risky/irreversible action MUST require explicit human confirmation before it runs; no
    human available is not consent)."""
    del action, risk_class
    return False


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


def _read_screenshot(ref: str) -> bytes:
    if not ref:
        return b""
    path = Path(ref)
    return path.read_bytes() if path.is_file() else b""


def _summarize_decision(decision: DiscoveryDecision) -> str:
    return f"Step {decision.step_index}: {decision.chosen_action.kind} — {decision.reasoning}"


def run_discovery(
    *,
    goal: str,
    target_entry_point: str,
    run_id: str,
    adapter: SurfaceAdapter,
    llm_client: DiscoveryLLM,
    evidence: EvidenceWriter,
    policy: AllowlistConfig,
    max_steps: int = DEFAULT_MAX_STEPS,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    dead_end_window: int = DEAD_END_WINDOW,
    confirm_risky_action: ConfirmRiskyAction = _default_confirm_risky_action,
    lease_store: LeaseStore | None = None,
) -> DiscoveryRun:
    """Run one discovery attempt to completion (or to a stopping condition). `lease_store`,
    if given, is what lets a genuine dead-end escalate to a human via the operator console
    (spec FR-034, User Story 4) instead of simply stopping — `None` (the default) preserves
    the pre-User-Story-4 behavior for every existing caller/test."""
    evidence.log_event("discovery_started", goal=goal, target_entry_point=target_entry_point)
    if lease_store is not None:
        lease_store.init_lease(run_id)

    # A deterministic first step: navigate to the given entry point. This is not a
    # model decision (the entry point is a fixed input, per FR-001), but it still goes
    # through authorize() like every other action.
    initial_action: Action = NavigateAction(url=target_entry_point)
    initial_decision = authorize(initial_action, current_url="about:blank", config=policy)
    if not initial_decision.allowed:
        evidence.log_event("action_refused", reason=initial_decision.reason, step_index=-1)
        return DiscoveryRun(
            run_id=run_id,
            goal=goal,
            target_entry_point=target_entry_point,
            stop_reason="policy_refused",
        )
    adapter.act(initial_action)

    decisions: list[DiscoveryDecision] = []
    recent_state_hashes: deque[str] = deque(maxlen=dead_end_window)
    history_summary = ""
    start_time = time.monotonic()
    step_index = 0
    stop_reason: StopReason
    finish: FinishDecision | None = None

    while True:
        if step_index >= max_steps:
            stop_reason = "step_budget"
            break
        if time.monotonic() - start_time > timeout_seconds:
            stop_reason = "timeout"
            break

        observation = adapter.observe()
        evidence.write_observation_snapshot(step_index, observation)

        if observation.state_hash in recent_state_hashes:
            evidence.log_event(
                "dead_end_detected",
                step_index=step_index,
                state_hash=observation.state_hash,
            )
            if lease_store is None:
                stop_reason = "dead_end"
                break

            request = InterventionRequest(
                run_id=run_id,
                capability_name_or_goal=goal,
                step_index=step_index,
                observation=observation,
                reason="no_progress",
                reason_detail=(
                    f"state_hash {observation.state_hash!r} repeated within the last "
                    f"{dead_end_window} observations — no progress detected"
                ),
                raised_at=datetime.now(UTC),
            )
            observation_ref = str(evidence.run_dir / f"step_{step_index:04d}_observation.json")
            lease_store.raise_intervention(request, pre_handoff_observation_ref=observation_ref)
            evidence.log_event("intervention_raised", step_index=step_index, reason="no_progress")

            resolution = lease_store.wait_for_resolution(run_id)
            evidence.log_event(
                "intervention_resolved",
                step_index=step_index,
                kind=resolution.kind,
                note=resolution.note,
            )
            if resolution.kind == "aborted":
                stop_reason = "human_aborted"
                break
            if resolution.kind == "failed":
                stop_reason = "dead_end"
                break
            # resumed: re-observe now, immediately, rather than waiting for the top of the
            # loop — this is the before/after comparison itself (spec FR-039, FR-040), not
            # just incidental re-entry. The state-hash window is then cleared so the
            # observation the human just fixed isn't immediately re-flagged as the same
            # dead end ("never assuming the state it left").
            post_handoff_observation = adapter.observe()
            post_ref = lease_store.record_post_handoff_observation(run_id, post_handoff_observation)
            evidence.log_event(
                "handoff_before_after",
                step_index=step_index,
                pre_handoff_observation_ref=observation_ref,
                post_handoff_observation_ref=post_ref,
            )
            recent_state_hashes.clear()
            continue
        recent_state_hashes.append(observation.state_hash)

        turn = llm_client.decide(
            goal=goal,
            elements=observation.elements,
            screenshot_bytes=_read_screenshot(observation.screenshot_ref),
            history_summary=history_summary,
        )

        if isinstance(turn, FinishDecision):
            evidence.log_event(
                "goal_declared_finished",
                step_index=step_index,
                summary=turn.summary,
                provider=turn.provider,
                model=turn.model,
            )
            finish = turn
            stop_reason = "goal_reached"
            break

        policy_decision = authorize(
            turn.action,
            current_url=observation.url,
            config=policy,
            risk_classifier=classify_risk,
        )
        if not policy_decision.allowed:
            evidence.log_event(
                "action_refused",
                step_index=step_index,
                reason=policy_decision.reason,
                action_kind=turn.action.kind,
            )
            stop_reason = "policy_refused"
            break

        human_confirmed = False
        if policy_decision.risk_class == "risky_irreversible":
            human_confirmed = confirm_risky_action(turn.action, policy_decision.risk_class)
            evidence.log_event(
                "risky_action_confirmation",
                step_index=step_index,
                action_kind=turn.action.kind,
                confirmed=human_confirmed,
            )
            if not human_confirmed:
                stop_reason = "policy_refused"
                break

        result = adapter.act(turn.action)

        decision = DiscoveryDecision(
            step_index=step_index,
            observation=observation,
            chosen_action=turn.action,
            reasoning=turn.reasoning,
            expected_postcondition=turn.expected_postcondition,
            post_observation=result.post_observation,
            succeeded=result.succeeded,
            risk_class=policy_decision.risk_class,
            human_confirmed=human_confirmed,
            provider=turn.provider,
            model=turn.model,
        )
        decisions.append(decision)
        evidence.log_event(
            "decision",
            step_index=step_index,
            action_kind=turn.action.kind,
            reasoning=turn.reasoning,
            expected_postcondition=turn.expected_postcondition,
            succeeded=result.succeeded,
            provider=turn.provider,
            model=turn.model,
        )
        history_summary += "\n" + _summarize_decision(decision)
        step_index += 1

    evidence.log_event("discovery_finished", stop_reason=stop_reason, step_count=len(decisions))

    return DiscoveryRun(
        run_id=run_id,
        goal=goal,
        target_entry_point=target_entry_point,
        decisions=decisions,
        stop_reason=stop_reason,
        finish_summary=finish.summary if finish else None,
        declared_output_sources=finish.output_sources if finish else {},
        declared_output_values=finish.observed_values if finish else {},
    )


__all__ = [
    "ConfirmRiskyAction",
    "DiscoveryDecision",
    "DiscoveryRun",
    "StopReason",
    "run_discovery",
]
