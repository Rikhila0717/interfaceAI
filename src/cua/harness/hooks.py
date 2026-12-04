"""The pluggable, priority-ordered action hook chain (spec EXT-5a; research.md §4;
data-model.md "EXT-5a — Harness hooks"). Every action `discovery/loop.py` and
`replay/executor.py` take already flows through `policy.authorize()` and (for discovery)
`evidence.log_event()` directly; this module re-expresses those existing choke points as an
ordered chain of `ToolCallHook`s so a future concern can be added by registering a new hook
with a chosen `priority`, never by editing either loop/executor again (FR-018).

Three built-in hooks ship with fixed default priorities — `SAFETY` (0), `REDACTION` (10),
`AUDIT_LOG` (20), ascending so the allowlist gate always runs first. Each is a thin,
one-line delegation to an existing function; no policy/audit logic is duplicated into a
hook (Constitution Principle IV)."""

from __future__ import annotations

import logging
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from cua.evidence.writer import EvidenceWriter
from cua.policy.engine import authorize
from cua.policy.models import AllowlistConfig
from cua.surface.protocol import Action, ActionResult

_logger = logging.getLogger(__name__)

SAFETY_PRIORITY = 0
REDACTION_PRIORITY = 10
AUDIT_LOG_PRIORITY = 20


class Allow(BaseModel):
    """An action may proceed."""

    model_config = ConfigDict(frozen=True)


class Deny(BaseModel):
    """An action must not proceed, with a human-readable reason (spec FR-016)."""

    model_config = ConfigDict(frozen=True)

    reason: str


HookDecision = Allow | Deny


class HookContext(BaseModel):
    """Everything a hook needs without reaching into loop/executor internals."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    mode: Literal["discovery", "replay"]
    step_index: int
    current_url: str


class ToolCallHook(Protocol):
    name: str
    priority: int

    def pre(self, action: Action, context: HookContext) -> HookDecision: ...

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None: ...


class HookChain:
    """An ordered collection of `ToolCallHook`s. `run_pre()` stops at the first `Deny`
    (fail-fast, fail-closed per FR-016/FR-019). `run_post()` runs every hook regardless of
    an individual hook's failure — a `post` hook cannot retroactively un-take an action that
    already happened; it can only fail to observe it, which must never crash the run."""

    def __init__(self) -> None:
        self._hooks: list[ToolCallHook] = []

    def register(self, hook: ToolCallHook) -> None:
        self._hooks.append(hook)

    def _ordered(self) -> list[ToolCallHook]:
        # `sorted()` is stable, so hooks registered at equal priority keep registration
        # order (spec's resolved Edge Case: deterministic tie-break).
        return sorted(self._hooks, key=lambda hook: hook.priority)

    def run_pre(self, action: Action, context: HookContext) -> HookDecision:
        for hook in self._ordered():
            try:
                decision = hook.pre(action, context)
            except Exception as exc:  # noqa: BLE001 - fail-closed per FR-019, any hook
                return Deny(reason=f"hook {hook.name!r} raised: {exc}")
            if isinstance(decision, Deny):
                return decision
        return Allow()

    def run_post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        for hook in self._ordered():
            try:
                hook.post(action, result, context)
            except Exception as exc:  # noqa: BLE001 - logged-and-swallowed, see class docstring
                _logger.warning("hook %r raised in post(): %s", hook.name, exc)


class SafetyHook:
    """Thin delegation to the existing `policy.authorize()` (Constitution IV) — the same
    allowlist gate `discovery/loop.py`/`replay/executor.py` called directly before this
    feature. `risk_class` (used separately for the risky-action human-confirmation flow,
    unrelated to this Allow/Deny gate) is not threaded through here: `authorize()`'s
    `allowed` outcome never depends on which risk classifier it was given."""

    name = "safety"
    priority = SAFETY_PRIORITY

    def __init__(self, *, policy: AllowlistConfig) -> None:
        self._policy = policy

    def pre(self, action: Action, context: HookContext) -> HookDecision:
        decision = authorize(action, current_url=context.current_url, config=self._policy)
        if not decision.allowed:
            return Deny(reason=decision.reason)
        return Allow()

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        del action, result, context


class RedactionHook:
    """Occupies the REDACTION slot in the chain, between SAFETY and AUDIT_LOG, so the
    concern is visibly represented in the fixed priority ordering the spec requires
    (allowlist before anything else could act on a since-logged view of the action).
    Deliberately does not call `evidence.redact()` itself: every write this chain's
    `AUDIT_LOG` hook (or any other evidence write in this codebase) makes already passes
    through `redact()` unconditionally — `evidence/logging.py`'s structlog processor chain
    and `EvidenceWriter._write_json()` both guarantee this independently of any hook. Adding
    a second call here would be a second implementation of the same guarantee (Constitution
    Principle IV), not a stronger one."""

    name = "redaction"
    priority = REDACTION_PRIORITY

    def pre(self, action: Action, context: HookContext) -> HookDecision:
        del action, context
        return Allow()

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        del action, result, context


class AuditLogHook:
    """Thin delegation to the existing `EvidenceWriter.log_event()`. `evidence` is optional
    because `replay/executor.py::execute_step()` already treats evidence as optional (a
    caller may replay with no evidence writer at all); when `None`, this hook no-ops rather
    than inventing a second "no evidence configured" convention."""

    name = "audit_log"
    priority = AUDIT_LOG_PRIORITY

    def __init__(self, *, evidence: EvidenceWriter | None) -> None:
        self._evidence = evidence

    def pre(self, action: Action, context: HookContext) -> HookDecision:
        del action, context
        return Allow()

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        if self._evidence is None:
            return
        self._evidence.log_event(
            "action_performed",
            mode=context.mode,
            step_index=context.step_index,
            action_kind=action.kind,
            succeeded=result.succeeded if result is not None else None,
        )


def build_default_hook_chain(
    *, policy: AllowlistConfig, evidence: EvidenceWriter | None
) -> HookChain:
    """The chain `discovery/loop.py`/`replay/executor.py` use when a caller does not supply
    its own — the three built-ins, pre-registered at their fixed priorities. A caller that
    wants an additional hook builds its own chain this way, registers the extra hook on it,
    and passes that chain in; no edit to either loop/executor is required (spec FR-018)."""
    chain = HookChain()
    chain.register(SafetyHook(policy=policy))
    chain.register(RedactionHook())
    chain.register(AuditLogHook(evidence=evidence))
    return chain


__all__ = [
    "SAFETY_PRIORITY",
    "REDACTION_PRIORITY",
    "AUDIT_LOG_PRIORITY",
    "Allow",
    "Deny",
    "HookDecision",
    "HookContext",
    "ToolCallHook",
    "HookChain",
    "SafetyHook",
    "RedactionHook",
    "AuditLogHook",
    "build_default_hook_chain",
]
