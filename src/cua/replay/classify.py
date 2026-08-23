"""Outcome/recovery/hard-failure classification (spec FR-024, FR-025). A runtime state is
classified as exactly one of: a known business outcome (never reported as a failure), a
condition matching a bounded `RecoveryPolicy` — whose action is performed here, budget
permitting, so the caller can retry — or left unclassified for the caller to report as a
hard failure. Business outcomes take priority over recovery policies: if both would match
the same state, the caller's intended answer wins over papering it over with a retry."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from cua.artifact.models import CapabilitySpec, OutcomeSignature, RecoveryPolicy
from cua.replay.resolver import evaluate_condition
from cua.surface.protocol import Observation, SurfaceAdapter

ClassificationKind = Literal["business_outcome", "recovered", "recovery_exhausted", "unclassified"]


class Classification(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ClassificationKind
    outcome: OutcomeSignature | None = None


def match_outcome(spec: CapabilitySpec, observation: Observation) -> OutcomeSignature | None:
    """The first `OutcomeSignature` (in declared order) whose detection condition holds."""
    for outcome in spec.known_outcomes:
        if evaluate_condition(outcome.detection, observation):
            return outcome
    return None


def match_recovery_policy(spec: CapabilitySpec, observation: Observation) -> RecoveryPolicy | None:
    """The first `RecoveryPolicy` (in declared order) whose trigger condition holds."""
    for policy in spec.recovery_policies:
        if evaluate_condition(policy.trigger, observation):
            return policy
    return None


def classify(
    spec: CapabilitySpec,
    observation: Observation,
    *,
    adapter: SurfaceAdapter,
    recovery_attempts_used: int,
) -> Classification:
    """Classify `observation` against `spec`'s known outcomes and recovery policies.

    `recovery_attempts_used` is how many times the caller has already retried the recovery
    action for the current failure — this function does not track state itself, so the
    caller (`replay/executor.py`) owns the retry loop and its budget bookkeeping.

    If a recovery policy matches and its budget is not exhausted, the recovery action is
    performed here (via `adapter.act()`) before returning `"recovered"` — the caller is
    expected to re-observe and retry the failed step. No action is performed for a business
    outcome or once a recovery policy's budget is exhausted.
    """
    outcome = match_outcome(spec, observation)
    if outcome is not None:
        return Classification(kind="business_outcome", outcome=outcome)

    policy = match_recovery_policy(spec, observation)
    if policy is not None:
        if recovery_attempts_used < policy.max_attempts:
            adapter.act(policy.action)
            return Classification(kind="recovered")
        return Classification(kind="recovery_exhausted")

    return Classification(kind="unclassified")


__all__ = [
    "Classification",
    "ClassificationKind",
    "classify",
    "match_outcome",
    "match_recovery_policy",
]
