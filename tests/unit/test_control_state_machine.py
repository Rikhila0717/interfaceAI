"""Load-bearing test (Constitution Principle VII): the control-transfer state machine (spec
FR-037, FR-038). Pure, in-memory logic against `ControlLease` — no filesystem, no network, no
browser."""

from __future__ import annotations

import pytest

from cua.control.lease import ControlError, acquire, require_holder, transfer


def test_a_fresh_lease_is_held_by_whoever_acquired_it() -> None:
    lease = acquire(session_id="s1", holder="agent")

    assert lease.holder == "agent"


def test_require_holder_passes_when_actor_matches() -> None:
    lease = acquire(session_id="s1", holder="agent")

    require_holder(lease, actor="agent")  # must not raise


def test_the_non_holder_is_refused() -> None:
    lease = acquire(session_id="s1", holder="agent")

    with pytest.raises(ControlError):
        require_holder(lease, actor="human")


def test_transfer_flips_the_holder_and_the_old_holder_is_now_refused() -> None:
    lease = acquire(session_id="s1", holder="agent")

    handed_off = transfer(lease, to="human")

    assert handed_off.holder == "human"
    with pytest.raises(ControlError):
        require_holder(handed_off, actor="agent")
    require_holder(handed_off, actor="human")  # must not raise


def test_human_held_lease_blocks_agent_action_until_explicitly_transferred_back() -> None:
    lease = acquire(session_id="s1", holder="agent")
    handed_off = transfer(lease, to="human")

    # The agent is refused for as long as the human holds it...
    with pytest.raises(ControlError):
        require_holder(handed_off, actor="agent")

    # ...until an explicit transfer back.
    handed_back = transfer(handed_off, to="agent", note="dismissed the dialog manually")

    require_holder(handed_back, actor="agent")  # must not raise
    assert handed_back.human_note == "dismissed the dialog manually"


def test_transfer_never_leaves_two_simultaneous_holders() -> None:
    """`ControlLease.holder` is a single scalar field — a transfer to `human` means the
    agent can never simultaneously pass `require_holder`, and vice versa."""
    lease = acquire(session_id="s1", holder="agent")
    handed_off = transfer(lease, to="human")

    agent_passed = True
    try:
        require_holder(handed_off, actor="agent")
    except ControlError:
        agent_passed = False
    human_passed = True
    try:
        require_holder(handed_off, actor="human")
    except ControlError:
        human_passed = False

    assert agent_passed != human_passed
