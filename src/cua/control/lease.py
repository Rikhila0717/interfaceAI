"""The control-transfer state machine (spec FR-037, FR-038) and its filesystem-backed
cross-process store. Two layers, deliberately separated:

- `acquire()` / `require_holder()` / `transfer()` are pure, in-memory functions over
  `ControlLease` — the load-bearing logic (Constitution VII), fully unit-testable with no
  filesystem, no network, no browser.
- `LeaseStore` persists a session's `ControlLease` and any open `InterventionRequest` as JSON
  files under `evidence/runs/<run_id>/`, so a stuck discovery/replay process and the
  separately-running `cua serve-console` process can coordinate through the filesystem — the
  same "no database, filesystem is the store" choice already made for `ArtifactStore`
  (Constitution IX). This is a single-operator tool: one filesystem, no concurrent writers
  racing on the same run, so plain read/write-a-JSON-file is adequate; a database-backed queue
  is the documented, unbuilt production upgrade path, not built here.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from cua.control.models import ControlHolder, ControlLease, InterventionRequest
from cua.surface.protocol import Observation


class ControlError(Exception):
    """Raised when the caller does not hold the lease it is trying to act under (spec
    FR-037: "the surface adapter's action methods check `ControlLease.holder` and refuse to
    act if it is not 'agent'")."""

    def __init__(self, actor: ControlHolder, lease: ControlLease) -> None:
        self.actor = actor
        self.lease = lease
        super().__init__(
            f"{actor!r} does not hold control of session {lease.session_id!r} "
            f"(held by {lease.holder!r})"
        )


def acquire(*, session_id: str, holder: ControlHolder) -> ControlLease:
    """A fresh lease, held by `holder` — every run starts with the agent holding its own
    session's lease."""
    return ControlLease(session_id=session_id, holder=holder, acquired_at=datetime.now(UTC))


def require_holder(lease: ControlLease, *, actor: ControlHolder) -> None:
    """Raise `ControlError` if `actor` does not currently hold `lease`. The one check every
    control-sensitive action must pass — called from `PlaywrightAdapter.act()` and from the
    operator console's resume/abort/fail handlers, never re-implemented."""
    if lease.holder != actor:
        raise ControlError(actor, lease)


def transfer(lease: ControlLease, *, to: ControlHolder, note: str | None = None) -> ControlLease:
    """Hand control from the current holder to `to` (spec FR-037, FR-038) — the sole path
    that changes `ControlLease.holder`. `note` is the human's note, recorded on hand-back
    (spec FR-040) — passed when `to="agent"`; `None` otherwise."""
    return lease.model_copy(
        update={"holder": to, "acquired_at": datetime.now(UTC), "human_note": note}
    )


ResolutionKind = Literal["resumed", "aborted", "failed"]


class Resolution:
    """How an open `InterventionRequest` was resolved (spec FR-041's Resume/Abort/Fail)."""

    __slots__ = ("kind", "note", "lease")

    def __init__(self, kind: ResolutionKind, note: str, lease: ControlLease) -> None:
        self.kind = kind
        self.note = note
        self.lease = lease


class LeaseStore:
    """Persists one run's `ControlLease` and open `InterventionRequest` (if any) under
    `evidence/runs/<run_id>/` — `lease.json` and `intervention.json`. The stuck run process
    and the operator console process each hold their own `LeaseStore` instance pointed at the
    same `evidence_base_dir`; they coordinate purely through these files."""

    def __init__(self, evidence_base_dir: Path) -> None:
        self._base_dir = evidence_base_dir

    def _run_dir(self, run_id: str) -> Path:
        return self._base_dir / "runs" / run_id

    def _lease_path(self, run_id: str) -> Path:
        return self._run_dir(run_id) / "lease.json"

    def _intervention_path(self, run_id: str) -> Path:
        return self._run_dir(run_id) / "intervention.json"

    def init_lease(self, run_id: str) -> ControlLease:
        """Called once, at the start of a run: the agent holds its own session's lease."""
        lease = acquire(session_id=run_id, holder="agent")
        self._write_lease(run_id, lease)
        return lease

    def read_lease(self, run_id: str) -> ControlLease:
        path = self._lease_path(run_id)
        return ControlLease.model_validate_json(path.read_text(encoding="utf-8"))

    def _write_lease(self, run_id: str, lease: ControlLease) -> None:
        path = self._lease_path(run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(lease.model_dump_json(), encoding="utf-8")

    def raise_intervention(
        self,
        request: InterventionRequest,
        *,
        pre_handoff_observation_ref: str,
    ) -> ControlLease:
        """The one place a stuck run pauses for a human (spec FR-034): persists `request`,
        transfers the lease to `human`, and returns the new lease. The caller is expected to
        call `wait_for_resolution()` next."""
        path = self._intervention_path(request.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(request.model_dump_json(), encoding="utf-8")

        lease = self.read_lease(request.run_id)
        handed_off = transfer(lease, to="human").model_copy(
            update={"pre_handoff_observation_ref": pre_handoff_observation_ref}
        )
        self._write_lease(request.run_id, handed_off)
        return handed_off

    def list_open_interventions(self) -> list[InterventionRequest]:
        """Every currently-open `InterventionRequest` — the operator console's `GET
        /interventions` (spec R6.1)."""
        runs_dir = self._base_dir / "runs"
        if not runs_dir.is_dir():
            return []
        requests: list[InterventionRequest] = []
        for run_dir in sorted(runs_dir.iterdir()):
            path = run_dir / "intervention.json"
            if path.is_file():
                requests.append(InterventionRequest.model_validate_json(path.read_text()))
        return requests

    def get_intervention(self, run_id: str) -> InterventionRequest | None:
        path = self._intervention_path(run_id)
        if not path.is_file():
            return None
        return InterventionRequest.model_validate_json(path.read_text(encoding="utf-8"))

    def resume(self, run_id: str, *, note: str) -> ControlLease:
        """Console-side (spec FR-038, R6.4): transfer control back to the agent, recording
        the human's note (spec FR-040, R6.6). Clears the open intervention. The console
        cannot itself capture a post-handoff `Observation` — it holds no live surface
        connection (per contracts/operator-console.md: "the console coordinates the lease,
        it does not proxy pixels"); only the stuck run process can re-observe, once it
        regains control. See `record_post_handoff_observation()`."""
        return self._resolve(run_id, to="agent", note=note, kind="resumed")

    def abort(self, run_id: str, *, note: str) -> ControlLease:
        """Console-side (spec FR-041): ends the run cleanly — no further automated action.
        The caller (`run_discovery`/`replay_capability`) observes this via
        `wait_for_resolution()` and stops with a neutral, non-error outcome."""
        return self._resolve(run_id, to="human", note=note, kind="aborted")

    def fail(self, run_id: str, *, note: str) -> ControlLease:
        """Console-side (spec FR-041): ends the run reporting a hard failure with the
        human's note attached as context."""
        return self._resolve(run_id, to="human", note=note, kind="failed")

    def record_post_handoff_observation(self, run_id: str, observation: Observation) -> str:
        """Run-side (spec FR-039, FR-040): called by the stuck process once it regains
        control and has re-observed the live surface — completes the before/after comparison
        alongside the `pre_handoff_observation_ref` captured when the intervention was
        raised. Returns the written ref."""
        ref = self._run_dir(run_id) / "post_handoff_observation.json"
        ref.write_text(observation.model_dump_json(), encoding="utf-8")
        lease = self.read_lease(run_id)
        self._write_lease(
            run_id, lease.model_copy(update={"post_handoff_observation_ref": str(ref)})
        )
        return str(ref)

    def _resolve(
        self, run_id: str, *, to: ControlHolder, note: str, kind: ResolutionKind
    ) -> ControlLease:
        lease = self.read_lease(run_id)
        resolved = transfer(lease, to=to, note=note)
        # A resolution is tagged onto the lease file itself via a sibling marker file so
        # `wait_for_resolution()` (running in the stuck process) can tell resume apart from
        # abort/fail without the lease's `holder` field alone being ambiguous — `abort` and
        # `fail` both leave `holder="human"` (the agent never regains control), so the kind
        # must be recorded explicitly.
        self._write_lease(run_id, resolved)
        (self._run_dir(run_id) / "resolution.json").write_text(
            json.dumps({"kind": kind}), encoding="utf-8"
        )
        self._intervention_path(run_id).unlink(missing_ok=True)
        return resolved

    def wait_for_resolution(
        self,
        run_id: str,
        *,
        poll_interval_seconds: float = 1.0,
        timeout_seconds: float | None = None,
    ) -> Resolution:
        """Block until the open intervention for `run_id` is resolved (resume/abort/fail),
        polling the shared lease/resolution files. Called from the stuck discovery/replay
        process, which still holds its own live `SurfaceAdapter` — this only waits for
        permission to act again (or a terminal decision), it never proxies the human's
        actions itself (spec: "the console coordinates the lease, it does not proxy pixels")."""
        deadline = None if timeout_seconds is None else time.monotonic() + timeout_seconds
        resolution_path = self._run_dir(run_id) / "resolution.json"
        while True:
            if resolution_path.is_file():
                kind: ResolutionKind = json.loads(resolution_path.read_text())["kind"]
                lease = self.read_lease(run_id)
                resolution_path.unlink(missing_ok=True)
                return Resolution(kind, lease.human_note or "", lease)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"No resolution for run {run_id!r} within {timeout_seconds}s")
            time.sleep(poll_interval_seconds)


__all__ = [
    "ControlError",
    "LeaseStore",
    "Resolution",
    "ResolutionKind",
    "acquire",
    "require_holder",
    "transfer",
]
