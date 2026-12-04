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

from cua.control.lease import LeaseStore
from cua.control.models import InterventionRequest
from cua.discovery.checkpoint import DiscoveryCheckpoint, save_checkpoint
from cua.discovery.llm_client import DiscoveryLLM, FinishDecision, LLMUnavailableError
from cua.discovery.models import DiscoveryDecision, DiscoveryRun, StopReason
from cua.discovery.target_resolution import serialize_inventory
from cua.evidence.redact import redact, redact_inventory
from cua.evidence.writer import EvidenceWriter
from cua.harness.hooks import Deny, HookChain, HookContext, build_default_hook_chain
from cua.policy.models import AllowlistConfig, RiskClass
from cua.policy.risk import classify_risk
from cua.surface.protocol import (
    Action,
    NavigateAction,
    Observation,
    SurfaceAdapter,
    SurfaceUnavailableError,
)

DEFAULT_MAX_STEPS = 40
DEFAULT_TIMEOUT_SECONDS = 300.0
DEAD_END_WINDOW = 5
HISTORY_WINDOW = 15
# Deliberately generous — every discovery run observed live so far finished in 3-8 decided
# steps, well under this. It's a safety valve for pathological runs (loops, repeated
# recovery attempts) that need bounded prompt growth most, not a per-run optimization: a
# growing `history_summary` string resent in full on every LLM call was found live to
# contribute to exhausting a Groq free-tier TPM budget mid-run (beyond-assignment-scope,
# see research.md "LLM provider fallback"). Bounding it also benefits the Gemini path,
# whose prompt is built the same way.

ConfirmRiskyAction = Callable[[Action, RiskClass], bool]


def _default_confirm_risky_action(action: Action, risk_class: RiskClass) -> bool:
    """No confirmation mechanism was supplied — conservative default: refuse (spec FR-029:
    a risky/irreversible action MUST require explicit human confirmation before it runs; no
    human available is not consent)."""
    del action, risk_class
    return False


def _read_screenshot(ref: str) -> bytes:
    if not ref:
        return b""
    path = Path(ref)
    return path.read_bytes() if path.is_file() else b""


def _summarize_decision(decision: DiscoveryDecision) -> str:
    return f"Step {decision.step_index}: {decision.chosen_action.kind} — {decision.reasoning}"


def _bounded_history_summary(decisions: list[DiscoveryDecision]) -> str:
    """The last `HISTORY_WINDOW` decisions, not the full run — computed fresh each call
    rather than accumulated, so prompt size is bounded regardless of how long a run runs.
    Prefixes an omission marker when truncating, so the model isn't misled into thinking a
    long run is still on its first few steps."""
    window = decisions[-HISTORY_WINDOW:]
    omitted = len(decisions) - len(window)
    lines = [_summarize_decision(d) for d in window]
    if omitted > 0:
        lines.insert(0, f"[{omitted} earlier step(s) omitted]")
    return "\n".join(lines)


def _escalate_resume_mismatch(
    *,
    run_id: str,
    goal: str,
    resume_from: DiscoveryCheckpoint,
    fresh_observation: Observation,
    evidence: EvidenceWriter,
    lease_store: LeaseStore | None,
) -> StopReason | None:
    """A resumed run's freshly re-observed state doesn't match what the checkpoint recorded
    (spec FR-024, research.md §5) — raise exactly the same kind of human-decision request the
    existing dead-end path raises, rather than guessing and continuing. Returns `None` if the
    operator resolved it as `resumed` (caller should re-observe once more and proceed); a
    `StopReason` otherwise."""
    evidence.log_event(
        "resume_state_mismatch",
        step_index=resume_from.last_completed_step_index,
        expected_state_hash=resume_from.last_state_hash,
        observed_state_hash=fresh_observation.state_hash,
    )
    if lease_store is None:
        return "dead_end"

    request = InterventionRequest(
        run_id=run_id,
        capability_name_or_goal=goal,
        step_index=resume_from.last_completed_step_index,
        observation=fresh_observation,
        reason="no_progress",
        reason_detail=(
            f"resume: live state_hash {fresh_observation.state_hash!r} does not match the "
            f"checkpoint's recorded {resume_from.last_state_hash!r} — refusing to guess and "
            f"proceed"
        ),
        raised_at=datetime.now(UTC),
    )
    observation_ref = str(evidence.run_dir / "resume_mismatch_observation.json")
    lease_store.raise_intervention(request, pre_handoff_observation_ref=observation_ref)
    evidence.log_event(
        "intervention_raised",
        step_index=resume_from.last_completed_step_index,
        reason="no_progress",
    )
    resolution = lease_store.wait_for_resolution(run_id)
    evidence.log_event(
        "intervention_resolved",
        step_index=resume_from.last_completed_step_index,
        kind=resolution.kind,
        note=resolution.note,
    )
    if resolution.kind == "aborted":
        return "human_aborted"
    if resolution.kind == "failed":
        return "dead_end"
    return None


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
    hook_chain: HookChain | None = None,
    resume_from: DiscoveryCheckpoint | None = None,
) -> DiscoveryRun:
    """Run one discovery attempt to completion (or to a stopping condition). `lease_store`,
    if given, is what lets a genuine dead-end escalate to a human via the operator console
    (spec FR-034, User Story 4) instead of simply stopping — `None` (the default) preserves
    the pre-User-Story-4 behavior for every existing caller/test. `hook_chain`, if given,
    replaces the default safety/redaction/audit-log chain (spec EXT-5a) — a caller that
    wants an additional hook builds its own via `build_default_hook_chain()` plus
    `.register()`, and passes it here; `None` (the default) preserves today's exact
    behavior via the three built-ins alone. `resume_from`, if given (spec EXT-5b), resumes a
    crashed run from its last completed step instead of navigating to `target_entry_point` —
    `adapter` must already be a freshly relaunched surface (a crashed browser cannot itself
    be resumed, only relaunched); this function never launches one itself."""
    chain = hook_chain if hook_chain is not None else build_default_hook_chain(
        policy=policy, evidence=evidence
    )
    evidence.log_event(
        "discovery_started",
        goal=goal,
        target_entry_point=target_entry_point,
        resumed=resume_from is not None,
    )
    if lease_store is not None:
        lease_store.init_lease(run_id)

    decisions: list[DiscoveryDecision] = []
    recent_state_hashes: deque[str] = deque(maxlen=dead_end_window)
    start_time = time.monotonic()
    paused_seconds = 0.0
    # Time spent blocked in `wait_for_resolution()` below, excluded from the timeout check.
    # Found live: a run whose only real work took ~30s timed out the instant a human
    # resolved a dead-end intervention 4m49s later, because that whole wait counted against
    # `timeout_seconds` — the budget meant to catch a runaway AGENT, not a human taking their
    # time to review an escalation that exists specifically to let them deliberate. See
    # research.md "LLM provider fallback" for the full account (found during Groq-fallback
    # manual testing, but this is provider-agnostic — affects any long-pending intervention).
    step_index = 0
    resume_offset = 0
    redacted_field_count = 0
    # Counts only this invocation's segment, not restored across a resume (spec FR-031,
    # EXT-2) — `DiscoveryCheckpoint` does not carry a prior segment's count (data-model.md);
    # a declared, minor imprecision on a resumed run's total, not a dropped requirement.
    effective_max_steps = max_steps
    effective_timeout_seconds = timeout_seconds
    stop_reason: StopReason
    finish: FinishDecision | None = None

    if resume_from is None:
        # A deterministic first step: navigate to the given entry point. This is not a
        # model decision (the entry point is a fixed input, per FR-001), but it still goes
        # through the hook chain's SAFETY gate like every other action.
        initial_action: Action = NavigateAction(url=target_entry_point)
        initial_context = HookContext(
            run_id=run_id, mode="discovery", step_index=-1, current_url="about:blank"
        )
        initial_decision = chain.run_pre(initial_action, initial_context)
        if isinstance(initial_decision, Deny):
            evidence.log_event("action_refused", reason=initial_decision.reason, step_index=-1)
            return DiscoveryRun(
                run_id=run_id,
                goal=goal,
                target_entry_point=target_entry_point,
                stop_reason="policy_refused",
            )
        try:
            initial_result = adapter.act(initial_action)
        except SurfaceUnavailableError as exc:
            evidence.log_event("surface_unavailable", detail=str(exc), step_index=-1)
            return DiscoveryRun(
                run_id=run_id,
                goal=goal,
                target_entry_point=target_entry_point,
                stop_reason="surface_unavailable",
            )
        chain.run_post(initial_action, initial_result, initial_context)
    else:
        # Resume (spec EXT-5b, research.md §5): relaunch already done by the caller; navigate
        # to the checkpoint's last-known URL, re-observe, and refuse to guess if the live state
        # doesn't match what was recorded.
        navigate_action: Action = NavigateAction(url=resume_from.last_observation_url)
        resume_context = HookContext(
            run_id=run_id, mode="discovery", step_index=-1, current_url="about:blank"
        )
        resume_pre_decision = chain.run_pre(navigate_action, resume_context)
        if isinstance(resume_pre_decision, Deny):
            evidence.log_event(
                "action_refused", reason=resume_pre_decision.reason, step_index=-1
            )
            return DiscoveryRun(
                run_id=run_id,
                goal=goal,
                target_entry_point=target_entry_point,
                decisions=list(resume_from.recent_decisions),
                stop_reason="policy_refused",
            )
        try:
            navigate_result = adapter.act(navigate_action)
            fresh_observation = adapter.observe()
        except SurfaceUnavailableError as exc:
            evidence.log_event("surface_unavailable", detail=str(exc), step_index=-1)
            return DiscoveryRun(
                run_id=run_id,
                goal=goal,
                target_entry_point=target_entry_point,
                decisions=list(resume_from.recent_decisions),
                stop_reason="surface_unavailable",
            )
        chain.run_post(navigate_action, navigate_result, resume_context)

        if fresh_observation.state_hash != resume_from.last_state_hash:
            mismatch_outcome = _escalate_resume_mismatch(
                run_id=run_id,
                goal=goal,
                resume_from=resume_from,
                fresh_observation=fresh_observation,
                evidence=evidence,
                lease_store=lease_store,
            )
            if mismatch_outcome is not None:
                return DiscoveryRun(
                    run_id=run_id,
                    goal=goal,
                    target_entry_point=target_entry_point,
                    decisions=list(resume_from.recent_decisions),
                    stop_reason=mismatch_outcome,
                )
            # resumed: the operator fixed the live state; re-observe once more for a clean
            # baseline rather than trusting the now-stale `fresh_observation` above.
            try:
                adapter.observe()
            except SurfaceUnavailableError as exc:
                evidence.log_event("surface_unavailable", detail=str(exc), step_index=-1)
                return DiscoveryRun(
                    run_id=run_id,
                    goal=goal,
                    target_entry_point=target_entry_point,
                    decisions=list(resume_from.recent_decisions),
                    stop_reason="surface_unavailable",
                )

        decisions = list(resume_from.recent_decisions)
        resume_offset = resume_from.last_completed_step_index + 1
        step_index = resume_offset
        effective_max_steps = resume_from.remaining_max_steps
        effective_timeout_seconds = resume_from.remaining_timeout_seconds
        # `recent_state_hashes` deliberately starts empty, not seeded with the just-matched
        # state_hash — the loop's own first `adapter.observe()` below will see that same
        # state fresh and correctly treat it as step one of this segment, not a repeat.

    while True:
        if step_index - resume_offset >= effective_max_steps:
            stop_reason = "step_budget"
            break
        if time.monotonic() - start_time - paused_seconds > effective_timeout_seconds:
            stop_reason = "timeout"
            break

        try:
            observation = adapter.observe()
        except SurfaceUnavailableError as exc:
            evidence.log_event("surface_unavailable", detail=str(exc), step_index=step_index)
            stop_reason = "surface_unavailable"
            break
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

            wait_start = time.monotonic()
            resolution = lease_store.wait_for_resolution(run_id)
            paused_seconds += time.monotonic() - wait_start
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
            try:
                post_handoff_observation = adapter.observe()
            except SurfaceUnavailableError as exc:
                evidence.log_event("surface_unavailable", detail=str(exc), step_index=step_index)
                stop_reason = "surface_unavailable"
                break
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

        # Sensitive values scrubbed before the model sees them (spec FR-029, EXT-2,
        # research.md §3). `llm_client.decide()` itself redacts what it actually embeds in
        # the prompt (same `redact_inventory()`, applied to its own serialized copy — never
        # to `observation.elements`, which must stay unredacted for
        # `resolve_target()`/`current_value()` to keep working); this call, right before
        # `decide()`, recomputes the identical, deterministic redaction purely to obtain the
        # count FR-031 requires in the run summary — one real choke point (`redact()`), two
        # callers of it, never two rule sets.
        _, step_redacted_count = redact_inventory(serialize_inventory(observation.elements))
        redacted_field_count += step_redacted_count

        try:
            turn = llm_client.decide(
                goal=goal,
                elements=observation.elements,
                screenshot_bytes=_read_screenshot(observation.screenshot_ref),
                history_summary=redact(_bounded_history_summary(decisions)),
            )
        except LLMUnavailableError as exc:
            evidence.log_event("llm_unavailable", detail=str(exc), step_index=step_index)
            stop_reason = "llm_unavailable"
            break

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

        step_context = HookContext(
            run_id=run_id, mode="discovery", step_index=step_index, current_url=observation.url
        )
        pre_decision = chain.run_pre(turn.action, step_context)
        if isinstance(pre_decision, Deny):
            evidence.log_event(
                "action_refused",
                step_index=step_index,
                reason=pre_decision.reason,
                action_kind=turn.action.kind,
            )
            stop_reason = "policy_refused"
            break

        risk_class = classify_risk(turn.action)
        human_confirmed = False
        if risk_class == "risky_irreversible":
            human_confirmed = confirm_risky_action(turn.action, risk_class)
            evidence.log_event(
                "risky_action_confirmation",
                step_index=step_index,
                action_kind=turn.action.kind,
                confirmed=human_confirmed,
            )
            if not human_confirmed:
                stop_reason = "policy_refused"
                break

        try:
            result = adapter.act(turn.action)
        except SurfaceUnavailableError as exc:
            evidence.log_event("surface_unavailable", detail=str(exc), step_index=step_index)
            stop_reason = "surface_unavailable"
            break

        chain.run_post(turn.action, result, step_context)

        decision = DiscoveryDecision(
            step_index=step_index,
            observation=observation,
            chosen_action=turn.action,
            reasoning=turn.reasoning,
            expected_postcondition=turn.expected_postcondition,
            post_observation=result.post_observation,
            succeeded=result.succeeded,
            risk_class=risk_class,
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
            redacted_field_count=step_redacted_count,
        )

        # Checkpoint after every completed step (spec EXT-5b, FR-020) — crash-resumable from
        # exactly this point, never a coarser cadence (research.md §5).
        steps_taken_this_segment = step_index - resume_offset + 1
        save_checkpoint(
            evidence.run_dir,
            DiscoveryCheckpoint(
                run_id=run_id,
                goal=goal,
                target_entry_point=target_entry_point,
                last_completed_step_index=step_index,
                last_observation_url=result.post_observation.url,
                last_state_hash=result.post_observation.state_hash,
                recent_decisions=decisions[-HISTORY_WINDOW:],
                remaining_max_steps=effective_max_steps - steps_taken_this_segment,
                remaining_timeout_seconds=(
                    effective_timeout_seconds
                    - (time.monotonic() - start_time - paused_seconds)
                ),
                paused_seconds=paused_seconds,
                pending_intervention_run_id=None,
                checkpointed_at=datetime.now(UTC),
            ),
        )

        step_index += 1

    evidence.log_event(
        "discovery_finished",
        stop_reason=stop_reason,
        step_count=len(decisions),
        redacted_field_count=redacted_field_count,
    )

    return DiscoveryRun(
        run_id=run_id,
        goal=goal,
        target_entry_point=target_entry_point,
        decisions=decisions,
        stop_reason=stop_reason,
        finish_summary=finish.summary if finish else None,
        declared_output_sources=finish.output_sources if finish else {},
        declared_output_values=finish.observed_values if finish else {},
        redacted_field_count=redacted_field_count,
    )


__all__ = [
    "ConfirmRiskyAction",
    "DiscoveryDecision",
    "DiscoveryRun",
    "StopReason",
    "run_discovery",
]
