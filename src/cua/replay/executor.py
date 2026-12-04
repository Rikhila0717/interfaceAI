"""The deterministic replay step executor (spec FR-020–FR-026, R3.1–R3.8) — the production
execution path an AI agent triggers. No LLM call is reachable from this module: it imports
neither `discovery/` nor `google.genai` (Constitution Principle II)."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cua.artifact.models import (
    CapabilitySpec,
    CheckpointCondition,
    InputParamSpec,
    ReviewState,
    StepSpec,
)
from cua.artifact.override import InstitutionOverride, apply_override
from cua.control.lease import LeaseStore
from cua.control.models import InterventionRequest
from cua.evidence.redact import register_secret_value
from cua.evidence.writer import EvidenceWriter
from cua.harness.hooks import Deny, HookChain, HookContext, build_default_hook_chain
from cua.policy.models import AllowlistConfig
from cua.policy.risk import classify_risk
from cua.replay.classify import classify
from cua.replay.resolver import AmbiguousMatchError, NoMatchError, evaluate_condition, resolve
from cua.surface.protocol import (
    Action,
    ClickAction,
    KeyPressAction,
    NavigateAction,
    Observation,
    ReadAction,
    SelectAction,
    SurfaceAdapter,
    SurfaceUnavailableError,
    TargetDescriptor,
    TypeAction,
)


class DriftWarning(BaseModel):
    """A step's target resolved via a lower-priority signal than its best-ranked one — flagged
    for visibility, never treated as a failure (spec FR-021)."""

    model_config = ConfigDict(frozen=True)

    step_index: int
    expected_signal_rank: int
    matched_signal_rank: int


class ReplaySuccess(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["success"] = "success"
    outputs: dict[str, str]
    drift_warnings: list[DriftWarning] = Field(default_factory=list)


class ReplayBusinessOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["business_outcome"] = "business_outcome"
    code: str
    description: str


class ReplayHardFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["hard_failure"] = "hard_failure"
    failed_step_index: int
    expected: str
    observed: str
    error: str


ReplayResult = ReplaySuccess | ReplayBusinessOutcome | ReplayHardFailure


class ParameterValidationError(Exception):
    """A supplied parameter failed a required/type/`ValidationRule` check before any action was
    taken (spec: "Parameters are validated... before any action is taken"). Not a `ReplayResult`
    shape — this is a caller programming error, raised straight to the CLI."""


class StepExecutionError(Exception):
    """A step could not be executed as recorded: its target could not be resolved unambiguously,
    the action itself failed, or its checkpoint did not verify afterward. Carries the
    step/expected/observed triple `replay_capability()` needs to build a `ReplayHardFailure`
    (spec: "a failure stating which step, what was expected and what was actually observed")."""

    def __init__(self, step_index: int, expected: str, observed: str) -> None:
        self.step_index = step_index
        self.expected = expected
        self.observed = observed
        super().__init__(f"step {step_index}: expected {expected!r}, observed {observed!r}")


_PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _substitute(text: str, parameters: dict[str, object]) -> str:
    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        return str(parameters[name]) if name in parameters else match.group(0)

    return _PLACEHOLDER.sub(_replace, text)


def _substitute_parameters(action: Action, parameters: dict[str, object]) -> Action:
    """Fill `{param_name}` placeholders recorded in a step's `action_template` with the values
    supplied for this replay invocation (spec FR-009: typed input parameters supplied per
    invocation)."""
    if isinstance(action, TypeAction):
        return action.model_copy(update={"value": _substitute(action.value, parameters)})
    if isinstance(action, SelectAction):
        return action.model_copy(update={"value": _substitute(action.value, parameters)})
    if isinstance(action, NavigateAction):
        return action.model_copy(update={"url": _substitute(action.url, parameters)})
    if isinstance(action, KeyPressAction):
        return action.model_copy(update={"value": _substitute(action.value, parameters)})
    return action


def _substitute_condition(
    condition: CheckpointCondition, parameters: dict[str, object]
) -> CheckpointCondition:
    """Mirror of `_substitute_parameters` for a checkpoint's expected `value` — a
    `field_value_equals`/`text_present` checkpoint built from a parameterized `{name}` typed
    value must resolve against the same supplied parameter the action itself does, not the
    literal placeholder text."""
    if condition.value is None:
        return condition
    return condition.model_copy(update={"value": _substitute(condition.value, parameters)})


def _target_of(action: Action) -> TargetDescriptor | None:
    if isinstance(action, (ClickAction, TypeAction, SelectAction, ReadAction, KeyPressAction)):
        return action.target
    return None


def validate_parameters(spec: CapabilitySpec, parameters: dict[str, object]) -> None:
    """Validate `parameters` against `spec.input_parameters` (spec: "Parameters are validated
    ... before any action is taken"). Exposed publicly so callers (the CLI) can fail fast
    before paying the cost of launching a live surface, not just inside `replay_capability()`,
    which also calls this."""
    for param in spec.input_parameters:
        if param.required and param.name not in parameters:
            raise ParameterValidationError(f"missing required parameter {param.name!r}")
    for param in spec.input_parameters:
        if param.name in parameters:
            _validate_one(param, parameters[param.name])


def _validate_one(param: InputParamSpec, value: object) -> None:
    rule = param.validation
    if rule is None:
        return
    if rule.enum_values is not None and str(value) not in rule.enum_values:
        raise ParameterValidationError(
            f"{param.name}={value!r} not in allowed values {rule.enum_values}"
        )
    if rule.pattern is not None and re.fullmatch(rule.pattern, str(value)) is None:
        raise ParameterValidationError(
            f"{param.name}={value!r} does not match pattern {rule.pattern!r}"
        )
    if rule.min_value is not None or rule.max_value is not None:
        numeric = float(str(value))
        if rule.min_value is not None and numeric < rule.min_value:
            raise ParameterValidationError(f"{param.name}={value!r} below minimum {rule.min_value}")
        if rule.max_value is not None and numeric > rule.max_value:
            raise ParameterValidationError(f"{param.name}={value!r} above maximum {rule.max_value}")


def _resolve_secret_parameters(
    spec: CapabilitySpec, parameters: dict[str, object]
) -> dict[str, object]:
    """For each declared `secret: true` `InputParamSpec` present in `parameters`, treat the
    supplied value as an environment-variable NAME — a symbolic reference (spec FR-031:
    "resolved from the environment at execution time via their symbolic reference") — never
    the literal secret itself, so it never appears on the command line or in a stored
    parameters dict. The real value is looked up from `os.environ` just-in-time and
    registered with `redact()` before it can reach any evidence write."""
    resolved = dict(parameters)
    for param in spec.input_parameters:
        if not param.secret or param.name not in parameters:
            continue
        env_var_name = str(parameters[param.name])
        value = os.environ.get(env_var_name)
        if value is None:
            raise ParameterValidationError(
                f"secret parameter {param.name!r} references environment variable "
                f"{env_var_name!r}, which is not set"
            )
        register_secret_value(value)
        resolved[param.name] = value
    return resolved


def execute_step(
    step: StepSpec,
    *,
    adapter: SurfaceAdapter,
    policy: AllowlistConfig,
    parameters: dict[str, object],
    evidence: EvidenceWriter | None = None,
    hook_chain: HookChain | None = None,
    run_id: str | None = None,
) -> list[DriftWarning]:
    """Execute one recorded step: pre-check its target resolves unambiguously, authorize the
    action via the hook chain's SAFETY gate (spec EXT-5a), perform it, then verify its
    checkpoint. Never assumes an action worked (spec: "verifies each checkpoint before
    proceeding, never assuming an action worked"). `hook_chain`, if given, replaces the
    default safety/redaction/audit-log chain `replay_capability()` builds; `None` (the
    default, used by every existing direct caller/test) builds one from `policy`/`evidence`."""
    chain = (
        hook_chain
        if hook_chain is not None
        else build_default_hook_chain(policy=policy, evidence=evidence)
    )
    action = _substitute_parameters(step.action_template, parameters)
    observation = adapter.observe()

    drift_warnings: list[DriftWarning] = []
    target = _target_of(action)
    if target is not None:
        try:
            resolved = resolve(target, observation.elements)
        except AmbiguousMatchError as exc:
            raise StepExecutionError(step.index, target.label, str(exc)) from exc
        except NoMatchError as exc:
            raise StepExecutionError(step.index, target.label, "no matching element") from exc
        if resolved.is_drift:
            best_rank = min(signal.robustness_rank for signal in target.signals)
            drift_warnings.append(
                DriftWarning(
                    step_index=step.index,
                    expected_signal_rank=best_rank,
                    matched_signal_rank=resolved.resolved_signal.robustness_rank,
                )
            )

    step_context = HookContext(
        run_id=run_id or "", mode="replay", step_index=step.index, current_url=observation.url
    )
    pre_decision = chain.run_pre(action, step_context)
    if isinstance(pre_decision, Deny):
        raise StepExecutionError(step.index, "action authorized", pre_decision.reason)

    result = adapter.act(action)
    chain.run_post(action, result, step_context)
    if evidence is not None:
        evidence.write_observation_snapshot(step.index, result.post_observation)

    if not result.succeeded:
        raise StepExecutionError(
            step.index, step.checkpoint.description, result.error or "action failed"
        )
    checkpoint_condition = _substitute_condition(step.checkpoint.condition, parameters)
    if not evaluate_condition(checkpoint_condition, result.post_observation):
        raise StepExecutionError(
            step.index,
            step.checkpoint.description,
            f"checkpoint not met at {result.post_observation.url}",
        )

    return drift_warnings


def _extract_outputs(spec: CapabilitySpec, observation: Observation) -> dict[str, str]:
    """Re-read each declared output live from `observation` via its recorded `source` (spec:
    "returns the declared outputs to the caller") — never the stale discovery-time value."""
    outputs: dict[str, str] = {}
    for output in spec.outputs:
        if output.source is None:
            continue
        try:
            resolved = resolve(output.source, observation.elements)
        except AmbiguousMatchError as exc:
            raise StepExecutionError(
                spec.steps[-1].index, f"output {output.name!r} resolvable", str(exc)
            ) from exc
        except NoMatchError as exc:
            raise StepExecutionError(
                spec.steps[-1].index, f"output {output.name!r} resolvable", "no matching element"
            ) from exc
        element = resolved.element
        outputs[output.name] = element.attributes.get("text") or element.attributes.get("value", "")
    return outputs


def _escalate_unrecoverable(
    *,
    run_id: str | None,
    spec: CapabilitySpec,
    step_index: int,
    observation: Observation,
    expected: str,
    observed: str,
    error: str,
    adapter: SurfaceAdapter,
    lease_store: LeaseStore | None,
    evidence: EvidenceWriter | None,
) -> ReplayResult | None:
    """A step (or the overall success condition) matched no known outcome and no recovery
    policy. If no `lease_store` is configured, this is an immediate `ReplayHardFailure` — the
    pre-User-Story-4 behavior, unchanged for every existing caller. Otherwise (spec FR-034,
    User Story 4): raise an `InterventionRequest`, block for a human decision via the
    operator console, and either retry (returns `None` — the caller re-observes and
    re-verifies by simply continuing its loop, spec FR-039) or stop with a `ReplayHardFailure`
    carrying the operator's note, distinguishing abort (a clean stop) from fail (an explicit
    failure verdict) in the error text — `ReplayResult` has exactly three shapes
    (data-model.md), so neither invents a fourth."""
    if lease_store is None or run_id is None:
        return ReplayHardFailure(
            failed_step_index=step_index, expected=expected, observed=observed, error=error
        )

    pre_ref = ""
    if evidence is not None:
        pre_ref = str(evidence.write_observation_snapshot(step_index, observation))

    request = InterventionRequest(
        run_id=run_id,
        capability_name_or_goal=spec.name,
        step_index=step_index,
        observation=observation,
        reason="unrecoverable_condition",
        reason_detail=error,
        raised_at=datetime.now(UTC),
    )
    lease_store.raise_intervention(request, pre_handoff_observation_ref=pre_ref)
    if evidence is not None:
        evidence.log_event(
            "intervention_raised", step_index=step_index, reason="unrecoverable_condition"
        )

    resolution = lease_store.wait_for_resolution(run_id)
    if evidence is not None:
        evidence.log_event(
            "intervention_resolved",
            step_index=step_index,
            kind=resolution.kind,
            note=resolution.note,
        )

    if resolution.kind == "resumed":
        # Re-observe now, immediately — this is the before/after comparison itself (spec
        # FR-039, FR-040), not just incidental re-entry when the caller retries.
        post_observation = adapter.observe()
        post_ref = lease_store.record_post_handoff_observation(run_id, post_observation)
        if evidence is not None:
            evidence.log_event(
                "handoff_before_after",
                step_index=step_index,
                pre_handoff_observation_ref=pre_ref,
                post_handoff_observation_ref=post_ref,
            )
        return None
    if resolution.kind == "aborted":
        return ReplayHardFailure(
            failed_step_index=step_index,
            expected=expected,
            observed=observed,
            error=f"aborted by operator: {resolution.note}",
        )
    return ReplayHardFailure(
        failed_step_index=step_index,
        expected=expected,
        observed=observed,
        error=f"operator marked failed: {resolution.note}",
    )


def replay_capability(
    spec: CapabilitySpec,
    *,
    parameters: dict[str, object],
    adapter: SurfaceAdapter,
    policy: AllowlistConfig,
    evidence: EvidenceWriter | None = None,
    lease_store: LeaseStore | None = None,
    run_id: str | None = None,
    institution_override: InstitutionOverride | None = None,
    hook_chain: HookChain | None = None,
) -> ReplayResult:
    """Deterministically replay `spec` with no LLM involved in any decision (spec User Story 2).
    Every result is exactly one of `ReplaySuccess`/`ReplayBusinessOutcome`/`ReplayHardFailure` —
    a runtime condition is never left an unclassified exception (R3.6, R3.7, R3.8). `lease_store`
    and `run_id`, if both given, let an unrecoverable condition escalate to a human via the
    operator console (spec FR-034, User Story 4) instead of failing immediately.
    `institution_override`, if given, is merged onto `spec` first (spec FR-018, User Story 5)
    — patching only target signals and outcome detections, never the recorded step order,
    parameters, outputs, or success condition. `hook_chain`, if given, replaces the default
    safety/redaction/audit-log chain (spec EXT-5a) for every step of this run; `None` (the
    default) builds one from `policy`/`evidence`, preserving today's exact behavior."""
    chain = (
        hook_chain
        if hook_chain is not None
        else build_default_hook_chain(policy=policy, evidence=evidence)
    )
    if institution_override is not None:
        spec = apply_override(spec, institution_override)
    validate_parameters(spec, parameters)
    parameters = _resolve_secret_parameters(spec, parameters)
    if lease_store is not None and run_id is not None:
        lease_store.init_lease(run_id)

    drift_warnings: list[DriftWarning] = []
    recovery_attempts: dict[int, int] = {}

    try:
        step_index = 0
        while step_index < len(spec.steps):
            step = spec.steps[step_index]

            if classify_risk(step.action_template) == "risky_irreversible" and not (
                step.human_confirmed_when_recorded and spec.review_state == ReviewState.APPROVED
            ):
                # spec FR-030: a risky/irreversible step MAY run unattended only if it was
                # human-confirmed when recorded AND the artifact is approved; otherwise replay
                # MUST refuse. Refusal is a hard failure, not a business outcome or a recoverable
                # condition — this is a genuine policy gate, not something the flow itself
                # produced, so no known outcome or recovery policy should ever be expected to
                # paper over it.
                return ReplayHardFailure(
                    failed_step_index=step.index,
                    expected="risky step human-confirmed in an approved artifact",
                    observed=(
                        f"human_confirmed_when_recorded={step.human_confirmed_when_recorded}, "
                        f"review_state={spec.review_state.value}"
                    ),
                    error="refused: risky/irreversible step may not run unattended",
                )

            try:
                drift_warnings.extend(
                    execute_step(
                        step,
                        adapter=adapter,
                        policy=policy,
                        parameters=parameters,
                        evidence=evidence,
                        hook_chain=chain,
                        run_id=run_id,
                    )
                )
            except StepExecutionError as exc:
                observation = adapter.observe()
                attempts_used = recovery_attempts.get(step_index, 0)
                classification = classify(
                    spec, observation, adapter=adapter, recovery_attempts_used=attempts_used
                )
                if classification.kind == "business_outcome":
                    assert classification.outcome is not None
                    return ReplayBusinessOutcome(
                        code=classification.outcome.code,
                        description=classification.outcome.description,
                    )
                if classification.kind == "recovered":
                    recovery_attempts[step_index] = attempts_used + 1
                    continue
                escalated = _escalate_unrecoverable(
                    run_id=run_id,
                    spec=spec,
                    step_index=exc.step_index,
                    observation=observation,
                    expected=exc.expected,
                    observed=exc.observed,
                    error=str(exc),
                    adapter=adapter,
                    lease_store=lease_store,
                    evidence=evidence,
                )
                if escalated is not None:
                    return escalated
                continue  # resumed — re-observing and re-verifying is exactly retrying the step
            step_index += 1

        final_check_index = len(spec.steps)
        success_condition = _substitute_condition(spec.success_condition.condition, parameters)
        while True:
            final_observation = adapter.observe()
            if evaluate_condition(success_condition, final_observation):
                break
            attempts_used = recovery_attempts.get(final_check_index, 0)
            classification = classify(
                spec, final_observation, adapter=adapter, recovery_attempts_used=attempts_used
            )
            if classification.kind == "business_outcome":
                assert classification.outcome is not None
                return ReplayBusinessOutcome(
                    code=classification.outcome.code, description=classification.outcome.description
                )
            if classification.kind == "recovered":
                recovery_attempts[final_check_index] = attempts_used + 1
                continue
            escalated = _escalate_unrecoverable(
                run_id=run_id,
                spec=spec,
                step_index=spec.steps[-1].index,
                observation=final_observation,
                expected=spec.success_condition.description,
                observed=f"success condition not met at {final_observation.url}",
                error="overall success condition failed",
                adapter=adapter,
                lease_store=lease_store,
                evidence=evidence,
            )
            if escalated is not None:
                return escalated
            continue  # resumed — the loop re-observes and re-verifies on its own next iteration

        try:
            outputs = _extract_outputs(spec, final_observation)
        except StepExecutionError as exc:
            # An output's declared source failing to resolve is the same category of
            # unrecoverable condition as a step or the overall success condition failing — it
            # gets the same treatment (escalate if a console is available, else fail immediately)
            # rather than a silent third code path (see Determinism & error handling, REPORT.md).
            escalated = _escalate_unrecoverable(
                run_id=run_id,
                spec=spec,
                step_index=exc.step_index,
                observation=final_observation,
                expected=exc.expected,
                observed=exc.observed,
                error=str(exc),
                adapter=adapter,
                lease_store=lease_store,
                evidence=evidence,
            )
            if escalated is not None:
                return escalated
            # resumed — try extracting outputs again against the freshly re-observed page.
            post_resume_observation = adapter.observe()
            try:
                outputs = _extract_outputs(spec, post_resume_observation)
            except StepExecutionError as retry_exc:
                return ReplayHardFailure(
                    failed_step_index=retry_exc.step_index,
                    expected=retry_exc.expected,
                    observed=retry_exc.observed,
                    error=str(retry_exc),
                )
    except SurfaceUnavailableError as exc:
        # The surface itself is gone — a crashed renderer (found live: OOM-killed mid-run,
        # `PlaywrightAdapter` detected it via the `crash` event) or a closed page (e.g. a
        # long-pending intervention outliving the browser). Neither is a business outcome or
        # a recoverable condition to `classify()` against — there's nothing left to observe —
        # and re-raising here would violate this function's own contract that a runtime
        # condition is never left an unclassified exception (R3.6, R3.7, R3.8; mirrors how
        # `discovery/loop.py` treats the identical condition as a distinct clean stop, not an
        # escalation, since a dead surface can't be handed off to a human on the same session).
        if evidence is not None:
            evidence.log_event("surface_unavailable", detail=str(exc))
        return ReplayHardFailure(
            failed_step_index=step_index,
            expected="surface available",
            observed=str(exc),
            error=f"surface unavailable: {exc}",
        )

    return ReplaySuccess(outputs=outputs, drift_warnings=drift_warnings)


__all__ = [
    "DriftWarning",
    "ParameterValidationError",
    "ReplayBusinessOutcome",
    "ReplayHardFailure",
    "ReplayResult",
    "ReplaySuccess",
    "StepExecutionError",
    "execute_step",
    "replay_capability",
    "validate_parameters",
]
