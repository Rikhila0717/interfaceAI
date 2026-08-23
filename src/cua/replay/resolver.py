"""Locator ladder resolution (spec FR-020, FR-021) and checkpoint condition evaluation
(FR-011, FR-022) — both pure, data-only logic against an already-captured `Observation`.
Neither function here touches a live surface, so both are fully unit-testable with no
network, no model access, and no browser (Constitution Principle VII)."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict

from cua.artifact.models import CheckpointCondition
from cua.surface.protocol import Observation, ObservedElement, TargetDescriptor, TargetSignal


class ResolvedTarget(BaseModel):
    """The outcome of successfully resolving a `TargetDescriptor` against an `Observation`."""

    model_config = ConfigDict(frozen=True)

    element: ObservedElement
    resolved_signal: TargetSignal
    is_drift: bool


class AmbiguousMatchError(Exception):
    """A signal matched more than one element — replay stops rather than guesses (spec:
    "signals match more than one on-screen element... treat as ambiguous and stop"). Never
    falls through to a lower-priority signal to break the tie."""

    def __init__(self, signal: TargetSignal, count: int) -> None:
        self.signal = signal
        self.count = count
        super().__init__(
            f"Signal {signal.kind}={signal.value!r} matched {count} elements; ambiguous"
        )


class NoMatchError(Exception):
    """No signal in the target's ladder matched any element."""

    def __init__(self, target: TargetDescriptor) -> None:
        self.target = target
        super().__init__(f"No signal matched for target {target.label!r}")


_CSS_NAME_PATTERN = re.compile(r"^\[name=['\"](.+)['\"]\]$")


def _matches(element: ObservedElement, signal: TargetSignal) -> bool:
    if signal.kind == "dom_id":
        return bool(signal.value) and element.attributes.get("id", "") == signal.value
    if signal.kind == "accessible_name":
        return element.accessible_name == signal.value
    if signal.kind == "css_fallback":
        name_match = _CSS_NAME_PATTERN.match(signal.value)
        if name_match is not None:
            return element.attributes.get("name", "") == name_match.group(1)
        return False
    if signal.kind == "role_and_text":
        role, _, text = signal.value.partition(":")
        return element.role == role and element.attributes.get("text", "").startswith(text)
    return False  # frame_relative_position: not resolvable from Observation data alone


def resolve(target: TargetDescriptor, elements: list[ObservedElement]) -> ResolvedTarget:
    """Try each of `target.signals` in robustness order, scoped to `target.frame_path`. The
    first unambiguous match wins; a match via a lower-priority signal than the target's
    best-ranked one is flagged as drift, not a failure (FR-021)."""
    same_frame = [e for e in elements if e.frame_path == target.frame_path]
    best_rank = min(signal.robustness_rank for signal in target.signals)

    for signal in sorted(target.signals, key=lambda s: s.robustness_rank):
        matches = [element for element in same_frame if _matches(element, signal)]
        if len(matches) > 1:
            raise AmbiguousMatchError(signal, len(matches))
        if len(matches) == 1:
            return ResolvedTarget(
                element=matches[0],
                resolved_signal=signal,
                is_drift=signal.robustness_rank != best_rank,
            )
    raise NoMatchError(target)


def evaluate_condition(condition: CheckpointCondition, observation: Observation) -> bool:
    """Evaluate a structured `CheckpointCondition` against an `Observation` (FR-011, FR-022,
    FR-024). Used for step checkpoints, the overall success condition, and — via
    `replay/classify.py` — business-outcome and recovery-policy detection, so this is the
    one place condition semantics are defined."""
    if condition.kind == "url_matches":
        return condition.value is not None and condition.value in observation.url
    if condition.kind == "text_present":
        return condition.value is not None and any(
            condition.value in (element.attributes.get("text", "") or "")
            for element in observation.elements
        )
    if condition.kind == "element_present":
        return _find_by_label(observation.elements, condition.target_label) is not None
    if condition.kind == "element_absent":
        return _find_by_label(observation.elements, condition.target_label) is None
    if condition.kind == "field_value_equals":
        return condition.value is not None and any(
            element.attributes.get("value", "") == condition.value
            and (
                condition.target_label is None or element.accessible_name == condition.target_label
            )
            for element in observation.elements
        )
    return False


def _find_by_label(elements: list[ObservedElement], label: str | None) -> ObservedElement | None:
    if label is None:
        return None
    for element in elements:
        if element.accessible_name == label:
            return element
    return None


__all__ = [
    "ResolvedTarget",
    "AmbiguousMatchError",
    "NoMatchError",
    "resolve",
    "evaluate_condition",
]
