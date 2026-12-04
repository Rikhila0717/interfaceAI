"""Unit tests for pre-model redaction (spec FR-029/FR-030/FR-031, EXT-2, research.md §3):
`redact_inventory()` redacts only `text`/`value`/`accessible_name`, leaving `ref`/`role`/
`frame_path` untouched; a full discovery run (fake `DiscoveryLLM`, fake `SurfaceAdapter`)
against an observation carrying a registered-secret value still reaches `goal_reached` with
`redacted_field_count > 0`; a later step's resent `history_summary` does not contain a prior
step's raw sensitive `reasoning` text. No network, no model access, no real browser."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.loop import run_discovery
from cua.evidence.redact import (
    REDACTED,
    clear_registered_secrets,
    redact_inventory,
    register_secret_value,
)
from cua.evidence.writer import EvidenceWriter
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"
SECRET_PIN = "super-secret-pin-007"


@pytest.fixture(autouse=True)
def _clean_secret_registry() -> Iterator[None]:
    clear_registered_secrets()
    register_secret_value(SECRET_PIN)
    yield
    clear_registered_secrets()


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def _target() -> TargetDescriptor:
    return TargetDescriptor(
        label="PIN",
        signals=[
            TargetSignal(kind="accessible_name", value="PIN", robustness_rank=0),
            TargetSignal(kind="dom_id", value="pinField", robustness_rank=1),
        ],
    )


def _element_with_secret() -> ObservedElement:
    return ObservedElement(
        role="textbox",
        accessible_name="PIN",
        bounds=BoundingBox(x=0, y=0, width=10, height=10),
        attributes={"id": "pinField", "text": SECRET_PIN, "value": SECRET_PIN},
    )


def _observation(state_hash: str) -> Observation:
    return Observation(
        run_id="r1",
        step_index=0,
        url=BASE_URL,
        elements=[_element_with_secret()],
        screenshot_ref="",
        state_hash=state_hash,
        captured_at=datetime.now(UTC),
    )


class _VaryingObservationAdapter:
    """A fresh `state_hash` on every `observe()` call — avoids tripping dead-end detection,
    which would otherwise stop the run before a second `decide()` call happens."""

    def __init__(self) -> None:
        self._count = 0
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        self._count += 1
        return _observation(f"state-{self._count}")

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


class _ClickThenFinishLLM:
    """Records every `history_summary` it was given — the second call's value is what this
    test inspects for leaked raw secret text from the first call's `reasoning`."""

    def __init__(self) -> None:
        self._calls = 0
        self.history_summaries: list[str] = []

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes
        self.history_summaries.append(history_summary)
        self._calls += 1
        if self._calls == 1:
            return ActionDecision(
                action=ClickAction(target=_target()),
                reasoning=f"the pin field currently shows {SECRET_PIN}",
                expected_postcondition="pin read",
            )
        return FinishDecision(output_sources={}, observed_values={}, summary="done")


def test_redact_inventory_redacts_text_value_accessible_name_only() -> None:
    serialized = [
        {
            "ref": "e3",
            "role": "textbox",
            "accessible_name": "PIN",
            "text": f"pin is {SECRET_PIN}",
            "value": SECRET_PIN,
            "frame_path": ["frame-a"],
        }
    ]

    redacted, count = redact_inventory(serialized)

    entry = redacted[0]
    assert entry["ref"] == "e3"
    assert entry["role"] == "textbox"
    assert entry["frame_path"] == ["frame-a"]
    assert entry["accessible_name"] == "PIN"  # unaffected — doesn't match any pattern/secret
    assert SECRET_PIN not in entry["text"]
    assert entry["value"] == REDACTED
    assert count == 2  # text and value changed; accessible_name did not


def test_redact_inventory_never_mutates_its_input() -> None:
    original_entry = {"ref": "e0", "role": "textbox", "value": SECRET_PIN}
    serialized = [original_entry]

    redact_inventory(serialized)

    assert original_entry["value"] == SECRET_PIN


def test_discovery_run_with_a_secret_observation_still_reaches_goal_with_fields_redacted(
    tmp_path: Path,
) -> None:
    adapter = _VaryingObservationAdapter()

    run = run_discovery(
        goal="read the pin",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=_ClickThenFinishLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
    )

    assert run.stop_reason == "goal_reached"
    assert run.redacted_field_count > 0


def test_resent_history_summary_does_not_contain_a_prior_steps_raw_secret(
    tmp_path: Path,
) -> None:
    adapter = _VaryingObservationAdapter()
    llm = _ClickThenFinishLLM()

    run = run_discovery(
        goal="read the pin",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=llm,
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
    )

    assert run.stop_reason == "goal_reached"
    assert len(llm.history_summaries) == 2
    # First call has no history yet.
    assert llm.history_summaries[0] == ""
    # Second call resends the first step's reasoning — redacted, not raw.
    second_history = llm.history_summaries[1]
    assert SECRET_PIN not in second_history
    assert REDACTED in second_history
