"""The session-scoped fault-injection toggle (spec FR-045): settable by query parameter
(persisted per session) or by CLI flag (the default for new sessions). Session state is an
in-memory dict keyed by a cookie — test-fixture state, not artifact/evidence state, so it is
deliberately not persisted anywhere durable."""

from __future__ import annotations

from typing import Literal, get_args

FaultKind = Literal[
    "none",
    "no_such_member",
    "validation_error",
    "permission_denied",
    "expired_session",
    "slow_load",
    "unexpected_dialog",
]

VALID_FAULTS: frozenset[str] = frozenset(get_args(FaultKind))

_default_fault: FaultKind = "none"
_session_faults: dict[str, FaultKind] = {}


def set_default_fault(fault: FaultKind) -> None:
    """Sets the fault every *new* session starts with (the `cua serve-mock --fault` flag)."""
    global _default_fault
    _default_fault = fault


def get_session_fault(session_id: str) -> FaultKind:
    return _session_faults.get(session_id, _default_fault)


def set_session_fault(session_id: str, fault: FaultKind) -> None:
    """Sets the fault for one session going forward (the `?fault=` query parameter)."""
    _session_faults[session_id] = fault


def reset_all() -> None:
    """Test/dev helper: clears all session state and the default fault."""
    global _default_fault
    _default_fault = "none"
    _session_faults.clear()
