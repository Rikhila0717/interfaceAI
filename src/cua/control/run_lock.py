"""The cross-process run lock (spec EXT-1 FR-011; research.md §2): at most one browser-using
run may be active at a time, across separate OS processes — a local `cua discover`/`cua
replay` invocation and a long-lived `cua mcp-serve` process are never the same process, so an
in-process `asyncio.Lock` alone cannot enforce this. A plain, filesystem-based exclusive lock
file is the smallest mechanism that works across processes without adding infrastructure
(Constitution IX) — the same "coordinate through a file under `evidence/`" pattern
`control/lease.py` already established for discovery/replay <-> console coordination.

A stale lock (the recorded `pid` is no longer a live process — e.g. the holder crashed) is
reclaimed automatically rather than left blocking forever, mirroring the rest of this
codebase's stance that a dead process must never leave a permanent blocking artifact (see
`SurfaceUnavailableError`)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

LOCK_FILENAME = ".active_run.lock"


class RunLockHolder(BaseModel):
    """Who currently holds the run lock — not itself exposed over any API, purely an
    implementation-internal coordination record."""

    model_config = ConfigDict(frozen=True)

    pid: int
    run_id: str
    acquired_at: datetime


class RunLockBusyError(Exception):
    """Raised when the run lock is already held by a live process (spec: a second request
    while one is in progress gets a clear "busy" answer, never a block or a corrupted run)."""

    def __init__(self, holder: RunLockHolder) -> None:
        self.holder = holder
        super().__init__(
            f"run lock already held by pid={holder.pid} run_id={holder.run_id!r} "
            f"(acquired at {holder.acquired_at.isoformat()})"
        )


def _lock_path(evidence_base_dir: Path) -> Path:
    return evidence_base_dir / LOCK_FILENAME


def _pid_is_alive(pid: int) -> bool:
    """`True` unless the PID is definitively gone. `os.kill(pid, 0)` sends no signal — it
    only probes existence/permission. A `PermissionError` means the process exists (owned by
    someone else); only `ProcessLookupError` means it is actually gone."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_holder(path: Path) -> RunLockHolder | None:
    try:
        return RunLockHolder.model_validate_json(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def try_acquire_run_lock(evidence_base_dir: Path, *, run_id: str) -> RunLockHolder:
    """Acquire the run lock for `run_id`, running as this process. Raises `RunLockBusyError`
    if a live process already holds it. A lock left by a now-dead process is reclaimed
    automatically — not treated as busy."""
    evidence_base_dir.mkdir(parents=True, exist_ok=True)
    path = _lock_path(evidence_base_dir)
    holder = RunLockHolder(pid=os.getpid(), run_id=run_id, acquired_at=datetime.now(UTC))

    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        existing = _read_holder(path)
        if existing is not None and _pid_is_alive(existing.pid):
            raise RunLockBusyError(existing) from None
        # Stale — the recorded holder is gone. Reclaim it.
        path.unlink(missing_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            # Lost a race with another reclaimer — report busy with whatever is there now.
            raced = _read_holder(path)
            raise RunLockBusyError(raced if raced is not None else holder) from exc

    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(holder.model_dump_json())
    return holder


def release_run_lock(evidence_base_dir: Path, holder: RunLockHolder) -> None:
    """Release the run lock — but only if it still records exactly this `holder`. Never
    clobbers a lock a different process has since legitimately (re)acquired, e.g. after this
    holder's own lock went stale and was reclaimed while this process was still unwinding."""
    path = _lock_path(evidence_base_dir)
    if _read_holder(path) == holder:
        path.unlink(missing_ok=True)


@contextmanager
def run_lock(evidence_base_dir: Path, *, run_id: str) -> Iterator[RunLockHolder]:
    """Convenience context manager: acquire for the duration of the `with` block, release on
    the way out (including on an exception). Raises `RunLockBusyError` immediately, before
    the block is entered, if another live process already holds it — callers never block
    waiting for the lock (spec: a busy response, not a queue)."""
    holder = try_acquire_run_lock(evidence_base_dir, run_id=run_id)
    try:
        yield holder
    finally:
        release_run_lock(evidence_base_dir, holder)


__all__ = [
    "RunLockBusyError",
    "RunLockHolder",
    "release_run_lock",
    "run_lock",
    "try_acquire_run_lock",
]
