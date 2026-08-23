"""`LeaseStore` — the filesystem-backed cross-process coordination for escalation (spec
FR-034, FR-037, FR-038, FR-040). Verifies genuine two-sided coordination: one thread plays
the stuck run (raises an intervention, blocks in `wait_for_resolution`), a second plays the
operator console (reads the open intervention, resolves it) — real file I/O, no mocking of
the store itself."""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cua.control.lease import ControlError, LeaseStore, require_holder
from cua.control.models import InterventionRequest
from cua.surface.protocol import Observation


def _observation(url: str) -> Observation:
    return Observation(
        run_id="r1",
        step_index=0,
        url=url,
        elements=[],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


def _request(run_id: str) -> InterventionRequest:
    return InterventionRequest(
        run_id=run_id,
        capability_name_or_goal="look up member 12345",
        step_index=2,
        observation=_observation("http://x/stuck"),
        reason="no_progress",
        reason_detail="state hash repeated 5 times",
        raised_at=datetime.now(UTC),
    )


def test_init_lease_is_held_by_the_agent(tmp_path: Path) -> None:
    store = LeaseStore(tmp_path)

    lease = store.init_lease("r1")

    assert lease.holder == "agent"
    require_holder(store.read_lease("r1"), actor="agent")


def test_raising_an_intervention_transfers_the_lease_to_the_human(tmp_path: Path) -> None:
    store = LeaseStore(tmp_path)
    store.init_lease("r1")

    store.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")

    lease = store.read_lease("r1")
    assert lease.holder == "human"
    with pytest.raises(ControlError):
        require_holder(lease, actor="agent")
    assert lease.pre_handoff_observation_ref == "ref-0"


def test_open_intervention_is_listed_until_resolved(tmp_path: Path) -> None:
    store = LeaseStore(tmp_path)
    store.init_lease("r1")
    store.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")

    assert [r.run_id for r in store.list_open_interventions()] == ["r1"]

    store.resume("r1", note="fixed it")

    assert store.list_open_interventions() == []


def test_resume_transfers_control_back_and_records_the_note(tmp_path: Path) -> None:
    store = LeaseStore(tmp_path)
    store.init_lease("r1")
    store.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")

    resolved = store.resume("r1", note="dismissed the dialog")

    assert resolved.holder == "agent"
    assert resolved.human_note == "dismissed the dialog"
    require_holder(store.read_lease("r1"), actor="agent")


def test_run_side_records_the_post_handoff_observation_after_resuming(tmp_path: Path) -> None:
    store = LeaseStore(tmp_path)
    store.init_lease("r1")
    store.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")
    store.resume("r1", note="dismissed the dialog")

    ref = store.record_post_handoff_observation("r1", _observation("http://x/fixed"))

    assert ref
    lease = store.read_lease("r1")
    assert lease.post_handoff_observation_ref == ref
    assert lease.pre_handoff_observation_ref == "ref-0"


def test_stuck_run_thread_unblocks_when_console_thread_resumes(tmp_path: Path) -> None:
    """The real coordination scenario: one thread is the stuck run (blocked in
    `wait_for_resolution`), a different thread is the operator console (resolves it) — two
    independent `LeaseStore` instances over the same directory, exactly as two OS processes
    (`cua discover`/`cua replay` and `cua serve-console`) would be."""
    run_side = LeaseStore(tmp_path)
    console_side = LeaseStore(tmp_path)
    run_side.init_lease("r1")
    run_side.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")

    results: list[str] = []

    def stuck_run() -> None:
        resolution = run_side.wait_for_resolution(
            "r1", poll_interval_seconds=0.05, timeout_seconds=5
        )
        results.append(resolution.kind)
        results.append(resolution.note)

    thread = threading.Thread(target=stuck_run)
    thread.start()

    # Give the stuck-run thread a moment to actually start polling before resolving, so this
    # genuinely exercises the blocking wait rather than racing it.
    threading.Event().wait(0.15)
    assert results == []  # still blocked

    console_side.resume("r1", note="handled manually")
    thread.join(timeout=5)

    assert results == ["resumed", "handled manually"]


def test_wait_for_resolution_times_out_if_never_resolved(tmp_path: Path) -> None:
    store = LeaseStore(tmp_path)
    store.init_lease("r1")
    store.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")

    with pytest.raises(TimeoutError):
        store.wait_for_resolution("r1", poll_interval_seconds=0.05, timeout_seconds=0.2)


def test_abort_and_fail_are_distinguishable_resolution_kinds(tmp_path: Path) -> None:
    store_a = LeaseStore(tmp_path / "a")
    store_a.init_lease("r1")
    store_a.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")
    store_a.abort("r1", note="giving up cleanly")
    resolution_a = store_a.wait_for_resolution("r1", poll_interval_seconds=0.05, timeout_seconds=1)
    assert resolution_a.kind == "aborted"
    assert resolution_a.note == "giving up cleanly"

    store_b = LeaseStore(tmp_path / "b")
    store_b.init_lease("r1")
    store_b.raise_intervention(_request("r1"), pre_handoff_observation_ref="ref-0")
    store_b.fail("r1", note="this is broken")
    resolution_b = store_b.wait_for_resolution("r1", poll_interval_seconds=0.05, timeout_seconds=1)
    assert resolution_b.kind == "failed"
    assert resolution_b.note == "this is broken"
