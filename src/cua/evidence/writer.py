"""The per-run evidence writer (spec FR-032, FR-033): every discovery run, replay run, and
escalation writes its structured log, per-step screenshots, observation snapshots, and
final result under one `evidence/runs/<run_id>/` directory. Every structured write passes
through `redact()` first — the same single choke point `evidence/logging.py` uses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from cua.evidence.logging import configure_logging, get_logger
from cua.evidence.redact import redact


class EvidenceWriter:
    """Owns one run's evidence directory: `evidence/runs/<run_id>/`."""

    def __init__(self, base_dir: Path, run_id: str) -> None:
        self.run_id = run_id
        self.run_dir = base_dir / "runs" / run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        configure_logging(self.run_dir / "log.jsonl")
        self._logger = get_logger(run_id=run_id)

    def log_event(self, event: str, **fields: Any) -> None:
        """Record one structured log entry (what was done and why — spec FR-032). Passes
        through `redact()` via the shared processor chain configured in `evidence/logging.py`.
        """
        self._logger.info(event, **fields)

    def _write_json(self, filename: str, data: BaseModel | dict[str, Any]) -> Path:
        payload = data.model_dump(mode="json") if isinstance(data, BaseModel) else data
        redacted = redact(payload)
        path = self.run_dir / filename
        path.write_text(json.dumps(redacted, indent=2, sort_keys=False), encoding="utf-8")
        return path

    def write_screenshot(self, step_index: int, png_bytes: bytes) -> Path:
        """Richer failure/escalation signal (spec FR-033): a PNG per step. Screenshots are
        visual evidence, not structured text — `redact()` does not apply to raw image bytes,
        matching FR-004's "screenshot as supporting context, never primary content"."""
        path = self.run_dir / f"step_{step_index:04d}.png"
        path.write_bytes(png_bytes)
        return path

    def write_observation_snapshot(
        self, step_index: int, observation: BaseModel | dict[str, Any]
    ) -> Path:
        """A snapshot of the observed screen state at one step (spec FR-033)."""
        return self._write_json(f"step_{step_index:04d}_observation.json", observation)

    def write_result(self, result: BaseModel | dict[str, Any]) -> Path:
        """The final `result.json` for this run."""
        return self._write_json("result.json", result)
