"""Unit tests for `evals/trajectory.py`'s wasted-step scoring (spec FR-026, research.md §7)
and the `--offline` scripted fake `DiscoveryLLM`'s determinism — against scripted
`DiscoveryRun` fixtures, no network, no model access, no real browser."""

from __future__ import annotations

from datetime import UTC, datetime

from cua.discovery.llm_client import ActionDecision
from cua.discovery.loop import DiscoveryDecision, DiscoveryRun
from cua.evals.trajectory import ScriptedOfflineLLM, build_trajectory_report, score_run
from cua.surface.protocol import (
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)

BASE_URL = "http://localhost:8000/"


def _target(label: str) -> TargetDescriptor:
    return TargetDescriptor(
        label=label,
        signals=[
            TargetSignal(kind="accessible_name", value=label, robustness_rank=0),
            TargetSignal(kind="dom_id", value=f"{label}-id", robustness_rank=1),
        ],
    )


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


def _decision(
    step_index: int,
    *,
    action: ClickAction | TypeAction,
    pre_hash: str,
    post_hash: str,
) -> DiscoveryDecision:
    return DiscoveryDecision(
        step_index=step_index,
        observation=_observation(pre_hash),
        chosen_action=action,
        reasoning="because",
        expected_postcondition="something changes",
        post_observation=_observation(post_hash),
        succeeded=True,
    )


def _run(
    run_id: str, decisions: list[DiscoveryDecision], stop_reason: str = "goal_reached"
) -> DiscoveryRun:
    return DiscoveryRun(
        run_id=run_id,
        goal="do a thing",
        target_entry_point=BASE_URL,
        decisions=decisions,
        stop_reason=stop_reason,  # type: ignore[arg-type]
    )


def test_step_is_wasted_when_post_observation_is_unchanged() -> None:
    decisions = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s0"),
    ]
    scored = score_run(_run("r1", decisions))
    assert scored.wasted_step_count == 1


def test_step_is_wasted_when_it_repeats_the_immediately_preceding_action_and_target() -> None:
    decisions = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s1"),
        _decision(1, action=ClickAction(target=_target("Next")), pre_hash="s1", post_hash="s2"),
    ]
    scored = score_run(_run("r1", decisions))
    # Step 0 genuinely progressed and is not a repeat of anything earlier; step 1 repeats
    # step 0's (kind, target) pair even though the state_hash also happened to change.
    assert scored.wasted_step_count == 1


def test_step_is_not_wasted_when_it_differs_and_state_changes() -> None:
    decisions = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s1"),
        _decision(
            1, action=TypeAction(target=_target("Field"), value="x"), pre_hash="s1", post_hash="s2"
        ),
    ]
    scored = score_run(_run("r1", decisions))
    assert scored.wasted_step_count == 0


def test_score_run_reports_goal_reached_and_step_count() -> None:
    decisions = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s1"),
    ]
    scored = score_run(_run("r1", decisions, stop_reason="goal_reached"))
    assert scored.goal_reached is True
    assert scored.step_count == 1

    scored_other = score_run(_run("r2", decisions, stop_reason="step_budget"))
    assert scored_other.goal_reached is False


def test_build_trajectory_report_aggregates_across_runs() -> None:
    progressing = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s1"),
        _decision(1, action=ClickAction(target=_target("Other")), pre_hash="s1", post_hash="s2"),
    ]
    stuck = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s0"),
    ]
    runs = [
        _run("r1", progressing, stop_reason="goal_reached"),
        _run("r2", stuck, stop_reason="step_budget"),
    ]

    report = build_trajectory_report(
        runs, goal="do a thing", target_entry_point=BASE_URL, offline=True
    )

    assert len(report.runs) == 2
    assert report.goal_reached_rate == 0.5
    assert report.steps_to_goal_median == 2  # only r1 reached the goal, at 2 steps
    assert report.wasted_step_total == 1  # the one unchanged-state step in r2
    assert report.stop_reason_distribution == {"goal_reached": 1, "step_budget": 1}
    assert report.offline is True


def test_build_trajectory_report_handles_no_completed_runs() -> None:
    stuck = [
        _decision(0, action=ClickAction(target=_target("Next")), pre_hash="s0", post_hash="s0"),
    ]
    report = build_trajectory_report(
        [_run("r1", stuck, stop_reason="dead_end")],
        goal="do a thing",
        target_entry_point=BASE_URL,
        offline=False,
    )
    assert report.goal_reached_rate == 0.0
    assert report.steps_to_goal_median == 0.0
    assert report.steps_to_goal_p90 == 0.0


def test_offline_scripted_llm_is_deterministic_given_the_same_observation_sequence() -> None:
    elements = [
        ObservedElement(
            role="button",
            accessible_name="Next",
            bounds=BoundingBox(x=0, y=0, width=10, height=10),
            attributes={"id": "next-btn"},
        )
    ]

    def run_once() -> list[tuple[str, str | None]]:
        llm = ScriptedOfflineLLM(steps_to_finish=2)
        turns: list[tuple[str, str | None]] = []
        for _ in range(4):
            turn = llm.decide(
                goal="g", elements=elements, screenshot_bytes=b"", history_summary=""
            )
            kind = type(turn).__name__
            label = None
            if isinstance(turn, ActionDecision) and isinstance(turn.action, ClickAction):
                label = turn.action.target.label
            turns.append((kind, label))
        return turns

    assert run_once() == run_once()


def test_offline_scripted_llm_finishes_once_no_elements_remain() -> None:
    llm = ScriptedOfflineLLM(steps_to_finish=5)
    turn = llm.decide(goal="g", elements=[], screenshot_bytes=b"", history_summary="")
    assert type(turn).__name__ == "FinishDecision"
