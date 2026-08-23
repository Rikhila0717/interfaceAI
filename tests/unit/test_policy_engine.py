"""Load-bearing test (Constitution Principle VII): `authorize()` is the single choke point
every action in discovery and replay passes through (spec FR-027, FR-028)."""

from __future__ import annotations

from cua.policy.engine import authorize
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.policy.risk import classify_risk
from cua.surface.protocol import (
    ClickAction,
    NavigateAction,
    ReadAction,
    TargetDescriptor,
    TargetSignal,
    WaitAction,
    WaitCondition,
)


def _target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Search button",
        signals=[
            TargetSignal(kind="accessible_name", value="Search", robustness_rank=0),
            TargetSignal(kind="dom_id", value="searchBtn", robustness_rank=1),
        ],
    )


def test_allowed_action_passes() -> None:
    config = AllowlistConfig(
        entries=[AllowlistEntry(url_pattern="http://localhost:8000/*", allowed_actions=["click"])]
    )
    action = ClickAction(target=_target())

    decision = authorize(action, current_url="http://localhost:8000/search", config=config)

    assert decision.allowed is True
    assert decision.reason


def test_action_outside_allowlist_is_refused() -> None:
    config = AllowlistConfig(entries=[])
    action = ClickAction(target=_target())

    decision = authorize(action, current_url="http://localhost:8000/search", config=config)

    assert decision.allowed is False
    assert "localhost:8000" in decision.reason


def test_action_kind_not_permitted_at_destination_is_refused() -> None:
    config = AllowlistConfig(
        entries=[AllowlistEntry(url_pattern="http://localhost:8000/*", allowed_actions=["read"])]
    )
    action = ClickAction(target=_target())

    decision = authorize(action, current_url="http://localhost:8000/search", config=config)

    assert decision.allowed is False
    assert "click" in decision.reason


def test_navigate_action_checked_against_its_own_destination_url() -> None:
    config = AllowlistConfig(
        entries=[
            AllowlistEntry(url_pattern="http://localhost:8000/*", allowed_actions=["navigate"])
        ]
    )
    action = NavigateAction(url="http://evil.example.com/")

    # current_url is still the allowed origin, but the navigate action's *target* URL is
    # what must be checked, not where the agent currently is.
    decision = authorize(action, current_url="http://localhost:8000/search", config=config)

    assert decision.allowed is False
    assert "evil.example.com" in decision.reason


def test_decision_carries_the_candidate_action() -> None:
    config = AllowlistConfig(
        entries=[AllowlistEntry(url_pattern="http://localhost:8000/*", allowed_actions=["click"])]
    )
    action = ClickAction(target=_target())

    decision = authorize(action, current_url="http://localhost:8000/search", config=config)

    assert decision.action == action


def _target_labeled(label: str) -> TargetDescriptor:
    return TargetDescriptor(
        label=label,
        signals=[
            TargetSignal(kind="accessible_name", value=label, robustness_rank=0),
            TargetSignal(kind="dom_id", value="x", robustness_rank=1),
        ],
    )


def test_form_submit_control_classifies_as_risky_irreversible() -> None:
    action = ClickAction(target=_target_labeled("Submit"))

    assert classify_risk(action) == "risky_irreversible"


def test_ordinary_click_classifies_as_safe_reversible() -> None:
    action = ClickAction(target=_target_labeled("Search"))

    assert classify_risk(action) == "safe_reversible"


def test_navigate_action_always_classifies_as_safe_reversible() -> None:
    action = NavigateAction(url="http://localhost:8000/members/12345/new-sub-account")

    assert classify_risk(action) == "safe_reversible"


def test_read_action_always_classifies_as_safe_reversible() -> None:
    action = ReadAction(target=_target_labeled("Submit"))

    assert classify_risk(action) == "safe_reversible"


def test_wait_action_always_classifies_as_safe_reversible() -> None:
    action = WaitAction(wait_for=WaitCondition(kind="fixed_delay", timeout_seconds=1))

    assert classify_risk(action) == "safe_reversible"
