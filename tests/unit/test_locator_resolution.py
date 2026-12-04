"""Load-bearing test (Constitution Principle VII): the locator resolution ladder. Pure,
data-only logic against already-captured `ObservedElement` data — no live surface, no
network, no browser (spec FR-020, FR-021)."""

from __future__ import annotations

import pytest

from cua.replay.resolver import AmbiguousMatchError, NoMatchError, resolve
from cua.surface.protocol import BoundingBox, ObservedElement, TargetDescriptor, TargetSignal

_BOX = BoundingBox(x=0, y=0, width=10, height=10)


def _element(*, frame_path: list[str] | None = None, **attrs: str) -> ObservedElement:
    return ObservedElement(
        role=attrs.pop("role", "textbox"),
        accessible_name=attrs.pop("accessible_name", None),
        bounds=_BOX,
        frame_path=frame_path or [],
        attributes=attrs,
    )


def test_resolves_highest_ranked_signal_first() -> None:
    target = TargetDescriptor(
        label="field",
        signals=[
            TargetSignal(kind="dom_id", value="memberId", robustness_rank=0),
            TargetSignal(kind="accessible_name", value="Member ID", robustness_rank=1),
        ],
    )
    elements = [
        _element(id="memberId", name="memberId"),
        _element(id="other", accessible_name="Something Else"),
    ]

    resolved = resolve(target, elements)

    assert resolved.element is elements[0]
    assert resolved.resolved_signal.kind == "dom_id"
    assert resolved.is_drift is False


def test_falls_through_to_lower_ranked_signal_and_flags_drift() -> None:
    target = TargetDescriptor(
        label="field",
        signals=[
            TargetSignal(kind="dom_id", value="memberId", robustness_rank=0),
            TargetSignal(kind="accessible_name", value="Member ID", robustness_rank=1),
        ],
    )
    # No element has id="memberId" — only the rank-1 signal can match.
    elements = [_element(id="", accessible_name="Member ID")]

    resolved = resolve(target, elements)

    assert resolved.resolved_signal.kind == "accessible_name"
    assert resolved.is_drift is True


def test_records_which_signal_matched() -> None:
    target = TargetDescriptor(
        label="field",
        signals=[
            TargetSignal(kind="dom_id", value="nope", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="button:Search", robustness_rank=1),
        ],
    )
    elements = [_element(role="button", text="Search", id="")]

    resolved = resolve(target, elements)

    assert resolved.resolved_signal.value == "button:Search"


def test_ambiguous_match_stops_rather_than_falling_through() -> None:
    """A signal matching more than one element is a stop condition — replay must never
    silently guess which one is correct, and must never fall through to a lower-priority
    signal to break the tie either (spec: "treat this as ambiguous and stop")."""
    target = TargetDescriptor(
        label="field",
        signals=[
            TargetSignal(kind="css_fallback", value="[name='memberId']", robustness_rank=0),
            TargetSignal(kind="dom_id", value="uniqueId", robustness_rank=1),
        ],
    )
    elements = [
        _element(name="memberId", id=""),
        _element(name="memberId", id="uniqueId"),  # also matches the rank-1 signal
    ]

    with pytest.raises(AmbiguousMatchError):
        resolve(target, elements)


def test_no_match_raises() -> None:
    target = TargetDescriptor(
        label="field",
        signals=[
            TargetSignal(kind="dom_id", value="nope", robustness_rank=0),
            TargetSignal(kind="accessible_name", value="Nope", robustness_rank=1),
        ],
    )
    elements = [_element(id="other", accessible_name="Something Else")]

    with pytest.raises(NoMatchError):
        resolve(target, elements)


def test_resolution_is_scoped_to_the_target_frame_path() -> None:
    target = TargetDescriptor(
        label="field",
        frame_path=["contentFrame"],
        signals=[
            TargetSignal(kind="dom_id", value="memberId", robustness_rank=0),
            TargetSignal(kind="accessible_name", value="Member ID", robustness_rank=1),
        ],
    )
    elements = [
        _element(id="memberId", frame_path=["otherFrame"]),  # same id, wrong frame
        _element(id="memberId", frame_path=["contentFrame"]),  # correct frame
    ]

    resolved = resolve(target, elements)

    assert resolved.element is elements[1]
