"""Unit tests for `discovery/checkpoint.py` (spec EXT-5b): atomic write (temp file +
`os.replace`), `redact()` applied before every write, and a `state_hash` mismatch on resume
raising a human-decision request instead of proceeding — tested against a fake
`SurfaceAdapter`/`DiscoveryLLM` and a real `LeaseStore` (a second thread plays the operator
console, exactly like `test_discovery_escalation.py`), no network, no model access, no real
browser."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from cua.control.lease import LeaseStore
from cua.discovery.checkpoint import DiscoveryCheckpoint, load_checkpoint, save_checkpoint
from cua.discovery.llm_client import DiscoveryTurn, FinishDecision
from cua.discovery.loop import run_discovery
from cua.evidence.redact import clear_registered_secrets, register_secret_value
from cua.evidence.writer import EvidenceWriter
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import Action, ActionResult, Observation

BASE_URL = "http://localhost:8000/"


@pytest.fixture(autouse=True)
def _clean_secret_registry() -> Iterator[None]:
    clear_registered_secrets()
    yield
    clear_registered_secrets()


def _observation(state_hash: str, url: str = BASE_URL) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=[],
        screenshot_ref="",
        state_hash=state_hash,
        captured_at=datetime.now(UTC),
    )


def _checkpoint(**overrides: object) -> DiscoveryCheckpoint:
    defaults: dict[str, object] = dict(
        run_id="r1",
        goal="do a thing",
        target_entry_point=BASE_URL,
        last_completed_step_index=0,
        last_observation_url=BASE_URL,
        last_state_hash="s0",
        recent_decisions=[],
        remaining_max_steps=10,
        remaining_timeout_seconds=100.0,
        paused_seconds=0.0,
        checkpointed_at=datetime.now(UTC),
    )
    defaults.update(overrides)
    return DiscoveryCheckpoint.model_validate(defaults)


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def test_save_checkpoint_writes_via_temp_file_then_os_replace(tmp_path: Path) -> None:
    calls: list[tuple[Path, Path]] = []
    real_replace = __import__("os").replace

    def _recording_replace(src: object, dst: object) -> None:
        calls.append((Path(str(src)), Path(str(dst))))
        real_replace(src, dst)

    with patch("cua.discovery.checkpoint.os.replace", side_effect=_recording_replace):
        final_path = save_checkpoint(tmp_path, _checkpoint())

    assert len(calls) == 1
    tmp_arg, dst_arg = calls[0]
    assert tmp_arg.name == "checkpoint.json.tmp"
    assert dst_arg == final_path
    assert final_path.is_file()
    assert not (tmp_path / "checkpoint.json.tmp").exists()


def test_save_checkpoint_redacts_the_full_payload_before_write(tmp_path: Path) -> None:
    register_secret_value("super-secret-pin")
    save_checkpoint(tmp_path, _checkpoint(goal="enter pin super-secret-pin and submit"))

    raw_text = (tmp_path / "checkpoint.json").read_text(encoding="utf-8")
    assert "super-secret-pin" not in raw_text
    assert "[REDACTED]" in raw_text


def test_load_checkpoint_round_trips_non_secret_fields(tmp_path: Path) -> None:
    original = _checkpoint(last_completed_step_index=3, last_state_hash="abc123")
    save_checkpoint(tmp_path, original)

    loaded = load_checkpoint(tmp_path)

    assert loaded.run_id == original.run_id
    assert loaded.last_completed_step_index == 3
    assert loaded.last_state_hash == "abc123"
    assert loaded.remaining_max_steps == original.remaining_max_steps


def test_load_checkpoint_raises_file_not_found_when_absent(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_checkpoint(tmp_path)


class _FixedAdapter:
    """Always reports the same observation, regardless of action — used to control exactly
    what `run_discovery()`'s resume preamble sees when it re-observes."""

    def __init__(self, *, state_hash: str) -> None:
        self._state_hash = state_hash
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        return _observation(self._state_hash)

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


class _FinishImmediatelyLLM:
    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        return FinishDecision(output_sources={}, observed_values={}, summary="done")


def test_resume_with_a_matching_state_hash_continues_without_re_executing(tmp_path: Path) -> None:
    adapter = _FixedAdapter(state_hash="s0")
    checkpoint = _checkpoint(last_state_hash="s0")

    run = run_discovery(
        goal="do a thing",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=_FinishImmediatelyLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        resume_from=checkpoint,
    )

    assert run.stop_reason == "goal_reached"
    # The resumed segment only ever navigated (to the checkpoint's last URL) — no step was
    # re-executed, since the checkpointed step (index 0) was already completed before the
    # (simulated) crash.
    assert [a.kind for a in adapter.acted] == ["navigate"]


def test_resume_with_no_lease_store_stops_as_dead_end_on_mismatch(tmp_path: Path) -> None:
    adapter = _FixedAdapter(state_hash="deadbeef00112233")
    checkpoint = _checkpoint(last_state_hash="s0")

    run = run_discovery(
        goal="do a thing",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=_FinishImmediatelyLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        resume_from=checkpoint,
        # lease_store omitted: no human available to ask.
    )

    assert run.stop_reason == "dead_end"
    # Only the resume preamble's navigate-to-last-known-URL happened — no step beyond that
    # was ever guessed at and taken.
    assert [a.kind for a in adapter.acted] == ["navigate"]


def test_resume_with_a_mismatched_state_hash_raises_a_human_decision_request(
    tmp_path: Path,
) -> None:
    adapter = _FixedAdapter(state_hash="deadbeef00112233")
    checkpoint = _checkpoint(last_state_hash="s0")
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        while not console_side_store.list_open_interventions():
            threading.Event().wait(0.02)
        request = console_side_store.list_open_interventions()[0]
        assert request.reason == "no_progress"
        console_side_store.resume(request.run_id, note="checked manually, it's fine")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    run = run_discovery(
        goal="do a thing",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=_FinishImmediatelyLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        resume_from=checkpoint,
        lease_store=run_side_store,
    )
    console_thread.join(timeout=5)

    assert run.stop_reason == "goal_reached"
    assert run_side_store.list_open_interventions() == []


def test_resume_mismatch_aborted_by_operator_stops_cleanly(tmp_path: Path) -> None:
    adapter = _FixedAdapter(state_hash="deadbeef00112233")
    checkpoint = _checkpoint(last_state_hash="s0")
    run_side_store = LeaseStore(tmp_path)
    console_side_store = LeaseStore(tmp_path)

    def operator_console() -> None:
        while not console_side_store.list_open_interventions():
            threading.Event().wait(0.02)
        console_side_store.abort("r1", note="not safe to continue")

    console_thread = threading.Thread(target=operator_console)
    console_thread.start()

    run = run_discovery(
        goal="do a thing",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=_FinishImmediatelyLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        resume_from=checkpoint,
        lease_store=run_side_store,
    )
    console_thread.join(timeout=5)

    assert run.stop_reason == "human_aborted"
    assert [a.kind for a in adapter.acted] == ["navigate"]
