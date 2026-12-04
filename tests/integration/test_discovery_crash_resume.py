"""Integration test for crash-resumable discovery (spec EXT-5b, FR-020, User Story 3):
start a real discovery run in a genuinely separate OS process, `SIGKILL` it mid-run once at
least one step has been checkpointed, then resume it and confirm no already-completed step
is re-executed. Uses fake `SurfaceAdapter`/`DiscoveryLLM` (module-level, so `multiprocessing`'s
`spawn` start method — the macOS/py3.13 default — can pickle them by reference) — no network,
no model access, no real browser; the only thing genuinely "real" here is the OS process
being killed, which is the one thing a unit test (`tests/unit/test_discovery_checkpoint.py`)
cannot exercise."""

from __future__ import annotations

import multiprocessing
import os
import signal
import time
from datetime import UTC, datetime
from pathlib import Path

from cua.discovery.checkpoint import load_checkpoint
from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.loop import run_discovery
from cua.evidence.writer import EvidenceWriter
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import (
    Action,
    ActionResult,
    ClickAction,
    Observation,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"
SLEEP_PER_STEP = 0.3


def _observation(state_hash: str) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=BASE_URL,
        elements=[],
        screenshot_ref="",
        state_hash=state_hash,
        captured_at=datetime.now(UTC),
    )


def _target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Next",
        signals=[
            TargetSignal(kind="accessible_name", value="Next", robustness_rank=0),
            TargetSignal(kind="dom_id", value="nextBtn", robustness_rank=1),
        ],
    )


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


class _SlowProgressingAdapter:
    """Each `act()` sleeps before returning — a deliberate, controllable window for the test
    process to deliver `SIGKILL` between two step completions, rather than racing a real
    browser's actual timing."""

    def __init__(self) -> None:
        self._count = 0

    def observe(self) -> Observation:
        self._count += 1
        return _observation(f"state-{self._count}")

    def act(self, action: Action) -> ActionResult:
        time.sleep(SLEEP_PER_STEP)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


class _ManyClicksLLM:
    """Keeps clicking indefinitely (well past any realistic kill window) — this process is
    never expected to finish; it exists only to be killed mid-flight."""

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        return ActionDecision(
            action=ClickAction(target=_target()),
            reasoning="keep going",
            expected_postcondition="moved",
        )


def _run_until_killed(run_dir: str, run_id: str) -> None:
    """The child process's entire job: run discovery with a slow adapter and an LLM that
    never finishes, until `SIGKILL` arrives from the parent."""
    evidence = EvidenceWriter(Path(run_dir), run_id=run_id)
    run_discovery(
        goal="click through many things",
        target_entry_point=BASE_URL,
        run_id=run_id,
        adapter=_SlowProgressingAdapter(),
        llm_client=_ManyClicksLLM(),
        evidence=evidence,
        policy=_policy(),
        max_steps=50,
    )


class _RecordingAdapter:
    """A fresh adapter for the resumed segment — its `acted` list starting empty is itself
    part of the proof that resume never re-executes a pre-crash step: if it did, those
    actions would have to flow through THIS adapter, and they don't. The FIRST explicit
    `observe()` call (the resume preamble's post-navigate re-observation, distinct from
    `act()`'s own internal post-observation) reports the SAME `state_hash` the checkpoint
    recorded — simulating that the relaunched page genuinely looks the same as it did right
    before the crash — so the resume path's state-hash match check succeeds and the run
    proceeds normally rather than escalating."""

    def __init__(self, *, matching_state_hash: str) -> None:
        self.acted: list[Action] = []
        self._matching_state_hash = matching_state_hash
        self._observe_calls = 0
        self._act_calls = 0

    def observe(self) -> Observation:
        self._observe_calls += 1
        if self._observe_calls == 1:
            return _observation(self._matching_state_hash)
        return _observation(f"resumed-state-{self._observe_calls}")

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        self._act_calls += 1
        return ActionResult(
            action=action,
            succeeded=True,
            post_observation=_observation(f"resumed-post-act-{self._act_calls}"),
        )


class _OneMoreClickThenFinishLLM:
    def __init__(self) -> None:
        self._calls = 0

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        self._calls += 1
        if self._calls > 1:
            return FinishDecision(output_sources={}, observed_values={}, summary="done")
        return ActionDecision(
            action=ClickAction(target=_target()),
            reasoning="last one",
            expected_postcondition="moved",
        )


def test_killed_discovery_resumes_without_repeating_a_completed_step(tmp_path: Path) -> None:
    run_id = "crash-resume-1"
    ctx = multiprocessing.get_context("spawn")
    process = ctx.Process(target=_run_until_killed, args=(str(tmp_path), run_id))
    process.start()
    assert process.pid is not None

    checkpoint_path = tmp_path / "runs" / run_id / "checkpoint.json"
    deadline = time.monotonic() + 15.0
    while not checkpoint_path.exists():
        assert time.monotonic() < deadline, "no checkpoint was written before the deadline"
        time.sleep(0.02)

    os.kill(process.pid, signal.SIGKILL)
    process.join(timeout=10)
    assert not process.is_alive()

    checkpoint = load_checkpoint(tmp_path / "runs" / run_id)
    completed_before_kill = checkpoint.last_completed_step_index
    assert completed_before_kill >= 0

    adapter = _RecordingAdapter(matching_state_hash=checkpoint.last_state_hash)
    evidence = EvidenceWriter(tmp_path, run_id=run_id)
    run = run_discovery(
        goal="click through many things",
        target_entry_point=BASE_URL,
        run_id=run_id,
        adapter=adapter,
        llm_client=_OneMoreClickThenFinishLLM(),
        evidence=evidence,
        policy=_policy(),
        max_steps=50,
        resume_from=checkpoint,
    )

    assert run.stop_reason == "goal_reached"
    # Exactly the resume navigate plus the one remaining click — none of the
    # `completed_before_kill + 1` already-completed steps were re-executed through this
    # (fresh) adapter.
    assert [a.kind for a in adapter.acted] == ["navigate", "click"]
    assert len(run.decisions) == len(checkpoint.recent_decisions) + 1
