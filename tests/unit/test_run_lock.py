"""The cross-process run lock (spec EXT-1 FR-011, research.md §2): at most one browser-using
run — whether a local `cua discover`/`cua replay` invocation or an assistant-triggered
`replay_workflow` MCP call, each its own OS process — may be active at a time. A plain,
filesystem-based exclusive lock file enforces this across processes, unlike an in-process
`asyncio.Lock`, which would only serialize calls within a single `cua mcp-serve` process and
would never see a concurrent local CLI invocation. Verifies genuine cross-process semantics:
acquire, busy-on-second-acquire, release, and reclaiming a lock left behind by a process that
is actually dead (a crash), never one that is merely slow."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from cua.control.run_lock import RunLockBusyError, release_run_lock, run_lock, try_acquire_run_lock


def _dead_pid() -> int:
    """A PID guaranteed to no longer be running — a real subprocess that has already exited
    and been reaped, not a guessed-at magic number."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_acquire_succeeds_when_no_lock_exists(tmp_path: Path) -> None:
    holder = try_acquire_run_lock(tmp_path, run_id="discover-aaaaaaaa")

    assert holder.run_id == "discover-aaaaaaaa"
    assert (tmp_path / ".active_run.lock").is_file()


def test_second_acquire_is_refused_while_the_first_holder_is_alive(tmp_path: Path) -> None:
    first = try_acquire_run_lock(tmp_path, run_id="discover-aaaaaaaa")

    with pytest.raises(RunLockBusyError) as exc_info:
        try_acquire_run_lock(tmp_path, run_id="replay-bbbbbbbb")

    assert exc_info.value.holder == first


def test_release_then_acquire_succeeds(tmp_path: Path) -> None:
    holder = try_acquire_run_lock(tmp_path, run_id="discover-aaaaaaaa")
    release_run_lock(tmp_path, holder)

    second = try_acquire_run_lock(tmp_path, run_id="replay-bbbbbbbb")

    assert second.run_id == "replay-bbbbbbbb"


def test_a_lock_left_by_a_dead_process_is_reclaimed_not_left_blocking_forever(
    tmp_path: Path,
) -> None:
    lock_path = tmp_path / ".active_run.lock"
    tmp_path.mkdir(parents=True, exist_ok=True)
    stale_pid = _dead_pid()
    lock_path.write_text(
        f'{{"pid": {stale_pid}, "run_id": "discover-deadbeef", '
        f'"acquired_at": "2026-01-01T00:00:00Z"}}',
        encoding="utf-8",
    )

    holder = try_acquire_run_lock(tmp_path, run_id="replay-bbbbbbbb")

    assert holder.run_id == "replay-bbbbbbbb"
    assert holder.pid != stale_pid


def test_release_never_clobbers_a_lock_since_reclaimed_by_someone_else(tmp_path: Path) -> None:
    """If this process's own lock went stale (e.g. it hung past some external timeout) and a
    second process already reclaimed it, this process's own (now-outdated) release call must
    never remove the new, legitimately-held lock."""
    first = try_acquire_run_lock(tmp_path, run_id="discover-aaaaaaaa")
    # Simulate the first holder's lock file having gone stale and been reclaimed by someone
    # else in the meantime.
    (tmp_path / ".active_run.lock").unlink()
    second = try_acquire_run_lock(tmp_path, run_id="replay-bbbbbbbb")

    release_run_lock(tmp_path, first)

    current = (tmp_path / ".active_run.lock").read_text(encoding="utf-8")
    assert second.run_id in current


def test_run_lock_context_manager_acquires_and_releases(tmp_path: Path) -> None:
    with run_lock(tmp_path, run_id="discover-aaaaaaaa") as holder:
        assert holder.run_id == "discover-aaaaaaaa"
        assert (tmp_path / ".active_run.lock").is_file()

    assert not (tmp_path / ".active_run.lock").is_file()


def test_run_lock_context_manager_releases_even_on_exception(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        with run_lock(tmp_path, run_id="discover-aaaaaaaa"):
            raise ValueError("boom")

    assert not (tmp_path / ".active_run.lock").is_file()


def test_run_lock_context_manager_raises_busy_without_acquiring(tmp_path: Path) -> None:
    try_acquire_run_lock(tmp_path, run_id="discover-aaaaaaaa")

    with pytest.raises(RunLockBusyError):
        with run_lock(tmp_path, run_id="replay-bbbbbbbb"):
            pytest.fail("should never enter the context when busy")
