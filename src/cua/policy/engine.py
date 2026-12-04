"""`authorize()` — the single policy choke point (Constitution Principle IV). Every action
taken in both `discovery/` and `replay/` MUST be authorized here before it reaches a
`SurfaceAdapter`; there is no second implementation of this check anywhere else."""

from __future__ import annotations

from collections.abc import Callable
from fnmatch import fnmatch

from cua.policy.models import AllowlistConfig, PolicyDecision, RiskClass
from cua.surface.protocol import Action

RiskClassifier = Callable[[Action], RiskClass]


def _default_risk_classifier(action: Action) -> RiskClass:
    """Placeholder used until `policy/risk.py` (built in User Story 3) supplies a real
    accessibility-tree-driven classifier. `authorize()`'s allowlist gate is fully real from
    the start (Constitution IV); only the *risk* classification depth is deferred."""
    return "safe_reversible"


def _destination(action: Action, *, current_url: str) -> str:
    """The URL an action's permission is checked against: a `navigate` action is checked
    against where it is going, every other action against where the agent currently is."""
    if action.kind == "navigate":
        return action.url
    return current_url


def authorize(
    action: Action,
    *,
    current_url: str,
    config: AllowlistConfig,
    risk_classifier: RiskClassifier = _default_risk_classifier,
) -> PolicyDecision:
    """Authorize one candidate action against the allowlist (spec FR-027, FR-028).

    The allowlist is default-deny: an action is allowed only if its destination matches at
    least one `AllowlistEntry.url_pattern` AND the action's kind is in that entry's
    `allowed_actions`. No entry, or a kind mismatch, is a refusal with a recorded reason
    (spec FR-002: the agent must never act outside the allowlist).
    """
    destination = _destination(action, current_url=current_url)
    risk_class = risk_classifier(action)

    matching_entries = [e for e in config.entries if fnmatch(destination, e.url_pattern)]
    if not matching_entries:
        return PolicyDecision(
            action=action,
            allowed=False,
            risk_class=risk_class,
            reason=f"No allowlist entry matches destination {destination!r}",
        )

    if not any(action.kind in entry.allowed_actions for entry in matching_entries):
        return PolicyDecision(
            action=action,
            allowed=False,
            risk_class=risk_class,
            reason=(
                f"Destination {destination!r} matched an allowlist entry, but action kind "
                f"{action.kind!r} is not permitted there"
            ),
        )

    return PolicyDecision(
        action=action,
        allowed=True,
        risk_class=risk_class,
        reason=f"Matched allowlist entry for {destination!r} permitting {action.kind!r}",
    )
