"""Crash-resumable discovery checkpointing (spec EXT-5b, FR-020; research.md §5;
data-model.md "EXT-5b — Discovery checkpoint"). Lives at
`evidence/runs/<run_id>/checkpoint.json`, a sibling of the existing
`log.jsonl`/`result.json`/`lease.json`/`intervention.json` — same directory, no new base
path introduced. Written only via `save_checkpoint()`, which redacts the full payload before
an atomic write (temp file + `os.replace()`), so a crash mid-write never leaves a
half-written, unreadable checkpoint, and no field can ever persist a registered secret or a
credential/PII-pattern match at rest (Constitution V)."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from cua.discovery.models import DiscoveryDecision
from cua.evidence.redact import redact

CHECKPOINT_FILENAME = "checkpoint.json"


class DiscoveryCheckpoint(BaseModel):
    """Resume state for one discovery run (data-model.md EXT-5b). `recent_decisions` is
    bounded to the same `HISTORY_WINDOW` already used for prompting (`discovery/loop.py`) —
    not the full run history — so a resumed run's `DiscoveryRun.decisions` may be missing
    decisions from before that window on a very long pre-crash run. This is a declared,
    accepted limitation (not a gap to close here): the checkpoint exists to resume
    *progress*, not to serve as a second, unbounded copy of the evidence log, and no
    acceptance scenario for this feature exercises a pre-crash run anywhere near
    `HISTORY_WINDOW` steps."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    goal: str
    target_entry_point: str
    last_completed_step_index: int
    last_observation_url: str
    last_state_hash: str
    recent_decisions: list[DiscoveryDecision] = Field(default_factory=list)
    remaining_max_steps: int
    remaining_timeout_seconds: float
    paused_seconds: float
    pending_intervention_run_id: str | None = None
    checkpointed_at: datetime


def save_checkpoint(run_dir: Path, checkpoint: DiscoveryCheckpoint) -> Path:
    """Redact the full payload, then write atomically: `checkpoint.json.tmp` in `run_dir`,
    then `os.replace()` to `checkpoint.json` — mirrors `EvidenceWriter._write_json`'s
    existing redact-before-write pattern, so there is still exactly one redaction choke
    point (Constitution IV), just two callers of it."""
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = redact(checkpoint.model_dump(mode="json"))
    final_path = run_dir / CHECKPOINT_FILENAME
    tmp_path = run_dir / f"{CHECKPOINT_FILENAME}.tmp"
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=False), encoding="utf-8")
    os.replace(tmp_path, final_path)
    return final_path


def load_checkpoint(run_dir: Path) -> DiscoveryCheckpoint:
    """Load `checkpoint.json` from `run_dir`. Raises `FileNotFoundError` if none exists —
    callers (the `cua discover --resume` CLI path) are expected to turn that into an
    operator-facing error, not a silent no-op."""
    path = run_dir / CHECKPOINT_FILENAME
    data = json.loads(path.read_text(encoding="utf-8"))
    return DiscoveryCheckpoint.model_validate(data)


__all__ = [
    "CHECKPOINT_FILENAME",
    "DiscoveryCheckpoint",
    "save_checkpoint",
    "load_checkpoint",
]
