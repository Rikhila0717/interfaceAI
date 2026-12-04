"""Step-sequence scoring for discovery runs (spec EXT-5c; research.md §7): how directly a
run reached its goal, not just whether it did. `cua eval trajectory --goal ... --runs N`
drives `discovery.loop.run_discovery()` N times — the real loop, never a simulated
stand-in (FR-025 acceptance scenario 5) — and this module turns the resulting
`DiscoveryRun`s into a `TrajectoryReport`. The orchestration loop itself (launching a
browser per run, acquiring the run lock) lives in `cli/main.py`'s `eval trajectory`
command, mirroring how `discover()`/`replay()` already own their own browser/run-lock
wiring; this module owns only the typed report shape, the scoring, the `--offline`
scripted fake `DiscoveryLLM`, and the report writer.
"""

from __future__ import annotations

import json
import re
import statistics
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.loop import DiscoveryDecision, DiscoveryRun, StopReason
from cua.discovery.target_resolution import resolve_target
from cua.evidence.redact import redact
from cua.surface.protocol import Action, ClickAction, ObservedElement


class RunTrajectory(BaseModel):
    """One scored run (data-model.md EXT-5c)."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    stop_reason: StopReason
    step_count: int
    wasted_step_count: int
    goal_reached: bool


class TrajectoryReport(BaseModel):
    """The aggregate scored output of N runs for one goal (data-model.md EXT-5c)."""

    model_config = ConfigDict(frozen=True)

    goal: str
    target_entry_point: str
    generated_at: datetime
    offline: bool
    runs: list[RunTrajectory] = Field(default_factory=list)
    steps_to_goal_median: float
    steps_to_goal_p90: float
    stop_reason_distribution: dict[str, int] = Field(default_factory=dict)
    goal_reached_rate: float
    wasted_step_total: int


def _action_signature(action: Action) -> tuple[str, str]:
    """The `(action.kind, target signal)` pair the spec's resolved wasted-step definition
    compares between consecutive steps. `target` covers click/type/select/read (and
    key_press when targeted); `navigate`'s `url` and `wait`'s condition stand in for a
    "target" on the two kinds that have none, so every `Action` variant yields a signature."""
    target = getattr(action, "target", None)
    if target is not None:
        return (action.kind, target.label)
    if action.kind == "navigate":
        return (action.kind, action.url)
    if action.kind == "wait":
        return (action.kind, action.wait_for.kind)
    return (action.kind, "")


def _is_wasted_step(decision: DiscoveryDecision, previous: DiscoveryDecision | None) -> bool:
    """Spec's resolved clarification (FR-026): wasted if the post-action observation shows
    no change from the pre-action one, OR this step's `(action.kind, target)` repeats the
    immediately preceding step's — either is sufficient on its own."""
    if decision.post_observation.state_hash == decision.observation.state_hash:
        return True
    if previous is not None and _action_signature(decision.chosen_action) == _action_signature(
        previous.chosen_action
    ):
        return True
    return False


def score_run(run: DiscoveryRun) -> RunTrajectory:
    """Score one `DiscoveryRun` — pure function over `run.decisions`, no new instrumentation
    needed (research.md §7)."""
    wasted = 0
    previous: DiscoveryDecision | None = None
    for decision in run.decisions:
        if _is_wasted_step(decision, previous):
            wasted += 1
        previous = decision
    return RunTrajectory(
        run_id=run.run_id,
        stop_reason=run.stop_reason,
        step_count=len(run.decisions),
        wasted_step_count=wasted,
        goal_reached=run.stop_reason == "goal_reached",
    )


def _percentile_90(values: list[int]) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return float(values[0])
    return statistics.quantiles(values, n=10)[8]


def build_trajectory_report(
    runs: list[DiscoveryRun], *, goal: str, target_entry_point: str, offline: bool
) -> TrajectoryReport:
    """Aggregate N scored runs into one report (FR-026). "Steps-to-goal" is computed only
    over runs that actually reached the goal — a run that stopped early for some other
    reason never had a "steps-to-goal" in the first place."""
    trajectories = [score_run(run) for run in runs]
    completed_steps = [t.step_count for t in trajectories if t.goal_reached]

    stop_reason_distribution: dict[str, int] = {}
    for trajectory in trajectories:
        stop_reason_distribution[trajectory.stop_reason] = (
            stop_reason_distribution.get(trajectory.stop_reason, 0) + 1
        )

    goal_reached_rate = (
        sum(1 for t in trajectories if t.goal_reached) / len(trajectories) if trajectories else 0.0
    )

    return TrajectoryReport(
        goal=goal,
        target_entry_point=target_entry_point,
        generated_at=datetime.now(UTC),
        offline=offline,
        runs=trajectories,
        steps_to_goal_median=statistics.median(completed_steps) if completed_steps else 0.0,
        steps_to_goal_p90=_percentile_90(completed_steps),
        stop_reason_distribution=stop_reason_distribution,
        goal_reached_rate=goal_reached_rate,
        wasted_step_total=sum(t.wasted_step_count for t in trajectories),
    )


class ScriptedOfflineLLM:
    """A deterministic, zero-network fake `DiscoveryLLM` for `--offline` trajectory runs
    (research.md §7): CI-cost-free, deterministic exercise of the scorer against a real
    `run_discovery()` loop — never used to produce a baseline/comparison report itself, since
    FR-027/FR-028 require the real provider chain for any cited number. Reuses the same
    `resolve_target()` every real `DiscoveryLLM` implementation uses, rather than inventing a
    second way to turn an `element_ref` into a `TargetDescriptor`. Clicks the first element of
    the current inventory on every step until `steps_to_finish` is reached, then declares the
    goal finished — fully deterministic given the same sequence of observations, with no
    internal randomness."""

    def __init__(self, *, steps_to_finish: int = 3) -> None:
        self._steps_to_finish = steps_to_finish
        self._calls = 0

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        del goal, screenshot_bytes, history_summary
        self._calls += 1
        if self._calls > self._steps_to_finish or not elements:
            return FinishDecision(
                output_sources={}, observed_values={}, summary="offline scripted finish"
            )
        return ActionDecision(
            action=ClickAction(target=resolve_target(elements, "e0")),
            reasoning="offline scripted step",
            expected_postcondition="progressed",
        )


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40] or "goal"


def _render_markdown(report: TrajectoryReport) -> str:
    lines = [
        "# Trajectory Report",
        "",
        f"- Goal: {report.goal}",
        f"- Target entry point: {report.target_entry_point}",
        f"- Generated at: {report.generated_at.isoformat()}",
        f"- Offline (scripted fake LLM): {report.offline}",
        f"- Runs: {len(report.runs)}",
        f"- Steps-to-goal median: {report.steps_to_goal_median}",
        f"- Steps-to-goal p90: {report.steps_to_goal_p90}",
        f"- Goal-reached rate: {report.goal_reached_rate:.2f}",
        f"- Wasted step total: {report.wasted_step_total}",
        "",
        "## Stop reason distribution",
        "",
    ]
    for reason, count in sorted(report.stop_reason_distribution.items()):
        lines.append(f"- {reason}: {count}")
    lines += [
        "",
        "## Per-run detail",
        "",
        "| run_id | stop_reason | steps | wasted | goal_reached |",
        "| --- | --- | --- | --- | --- |",
    ]
    for run in report.runs:
        lines.append(
            f"| {run.run_id} | {run.stop_reason} | {run.step_count} | "
            f"{run.wasted_step_count} | {run.goal_reached} |"
        )
    return "\n".join(lines) + "\n"


def write_trajectory_report(report: TrajectoryReport, out_dir: Path) -> tuple[Path, Path]:
    """Write `report` as both JSON and Markdown under `out_dir` (contracts/cli-additions.md),
    passed through `redact()` first like every other evidence write (Constitution V) — the
    goal/target strings are operator-supplied free text, not exempt from the same rule
    applied everywhere else."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = report.generated_at.strftime("%Y%m%dT%H%M%SZ")
    base = f"trajectory-{_slugify(report.goal)}-{stamp}"

    json_path = out_dir / f"{base}.json"
    payload = redact(report.model_dump(mode="json"))
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=False), encoding="utf-8")

    md_path = out_dir / f"{base}.md"
    md_path.write_text(redact(_render_markdown(report)), encoding="utf-8")

    return json_path, md_path


__all__ = [
    "RunTrajectory",
    "TrajectoryReport",
    "ScriptedOfflineLLM",
    "score_run",
    "build_trajectory_report",
    "write_trajectory_report",
]
