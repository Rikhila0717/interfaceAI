"""Unit tests for `evals/reliability.py` (spec EXT-4, FR-035-039; data-model.md "EXT-4 —
Reliability report"): variation-token parsing; `WorkflowOutcomeCounts`/`ReliabilityReport`
aggregation (overall/per-workflow/per-variation counts, success-rate math) against scripted
`ReplayResult`s via a fake `replay_fn`; a variation that cannot be constructed for a given
workflow (no registered `InstitutionOverride`) is omitted from `variations_tried`, never
silently counted. No network, no browser, no model access."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from cua.artifact.models import CapabilitySpec, Checkpoint, CheckpointCondition, StepSpec
from cua.evals.reliability import (
    UIVariation,
    VariationConstructionError,
    WorkflowOutcomeCounts,
    parse_variation_token,
    run_reliability_matrix,
)
from cua.replay.executor import (
    ReplayBusinessOutcome,
    ReplayHardFailure,
    ReplayResult,
    ReplaySuccess,
)
from cua.surface.protocol import NavigateAction


def _spec(name: str) -> CapabilitySpec:
    checkpoint = Checkpoint(
        description="entry", condition=CheckpointCondition(kind="url_matches", value="http://x/")
    )
    return CapabilitySpec(
        name=name,
        version=1,
        schema_version="1.0",
        content_hash="h",
        source_application="mock",
        source_application_version="1.0",
        goal_description="do a thing",
        steps=[
            StepSpec(
                index=0, action_template=NavigateAction(url="http://x/"), checkpoint=checkpoint
            )
        ],
        success_condition=checkpoint,
        created_at=datetime.now(UTC),
    )


def test_parse_variation_token_institution_only() -> None:
    variation = parse_variation_token("variant_b")

    assert variation == UIVariation(variation_id="variant_b", institution_override="variant_b")


def test_parse_variation_token_fault_only() -> None:
    variation = parse_variation_token("validation_error")

    assert variation == UIVariation(variation_id="validation_error", fault="validation_error")


def test_parse_variation_token_institution_and_fault_combined() -> None:
    variation = parse_variation_token("variant_b:validation_error")

    assert variation == UIVariation(
        variation_id="variant_b+validation_error",
        institution_override="variant_b",
        fault="validation_error",
    )


def test_parse_variation_token_unknown_fault_after_colon_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown fault"):
        parse_variation_token("variant_b:not_a_real_fault")


def test_workflow_outcome_counts_accumulates_each_result_kind() -> None:
    counts = WorkflowOutcomeCounts()
    counts = counts.with_result(ReplaySuccess(outputs={}))
    counts = counts.with_result(ReplaySuccess(outputs={}))
    counts = counts.with_result(ReplayBusinessOutcome(code="X", description="d"))
    counts = counts.with_result(
        ReplayHardFailure(failed_step_index=0, expected="a", observed="b", error="e")
    )

    assert counts.success == 2
    assert counts.business_outcome == 1
    assert counts.hard_failure == 1
    assert counts.total == 4


def test_matrix_runner_aggregates_scripted_results_overall_by_workflow_by_variation() -> None:
    scripted: list[ReplayResult] = [
        ReplaySuccess(outputs={}),
        ReplaySuccess(outputs={}),
        ReplayBusinessOutcome(code="X", description="d"),
        ReplayHardFailure(failed_step_index=0, expected="a", observed="b", error="e"),
    ]
    calls: list[tuple[str, str | None, str]] = []

    def fake_replay(spec: CapabilitySpec, override: object, run_id: str) -> ReplayResult:
        del spec, override
        calls.append((run_id, None, run_id))
        return scripted[len(calls) - 1]

    report = run_reliability_matrix(
        workflows=[_spec("wf-a")],
        variations=[UIVariation(variation_id="none", fault="none")],
        repeats=4,
        threshold=0.5,
        capabilities_dir=Path("/does/not/matter"),
        replay_fn=fake_replay,
    )

    assert report.overall == WorkflowOutcomeCounts(success=2, business_outcome=1, hard_failure=1)
    assert report.by_workflow["wf-a"] == report.overall
    assert report.by_variation["none"] == report.overall
    # (success + business_outcome) / total — a business outcome is a classified, expected
    # resolution, not a failure (Constitution VI: never conflate the two).
    assert report.overall_success_rate == pytest.approx(0.75)
    assert report.passed_threshold is True
    assert len(calls) == 4


def test_unconstructible_variation_is_omitted_from_variations_tried(tmp_path: Path) -> None:
    def fake_replay(spec: CapabilitySpec, override: object, run_id: str) -> ReplayResult:
        del spec, override, run_id
        return ReplaySuccess(outputs={})

    report = run_reliability_matrix(
        workflows=[_spec("wf-a")],
        variations=[
            UIVariation(variation_id="no_such_override", institution_override="no_such_override")
        ],
        repeats=2,
        threshold=0.0,
        capabilities_dir=tmp_path,  # no override file registered anywhere under here
        replay_fn=fake_replay,
    )

    assert report.variations_tried == []
    assert report.overall == WorkflowOutcomeCounts()
    assert report.overall_success_rate == 0.0


def test_a_constructible_variation_still_counts_even_if_another_is_not(tmp_path: Path) -> None:
    override_dir = tmp_path / "wf-a" / "overrides"
    override_dir.mkdir(parents=True)
    (override_dir / "variant_b.yaml").write_text(
        yaml.safe_dump({"applies_to_name": "wf-a", "institution_id": "variant_b"}),
        encoding="utf-8",
    )

    def fake_replay(spec: CapabilitySpec, override: object, run_id: str) -> ReplayResult:
        del spec, override, run_id
        return ReplaySuccess(outputs={})

    report = run_reliability_matrix(
        workflows=[_spec("wf-a")],
        variations=[
            UIVariation(variation_id="variant_b", institution_override="variant_b"),
            UIVariation(variation_id="no_such_override", institution_override="no_such_override"),
        ],
        repeats=1,
        threshold=0.0,
        capabilities_dir=tmp_path,
        replay_fn=fake_replay,
    )

    assert [v.variation_id for v in report.variations_tried] == ["variant_b"]
    assert report.overall == WorkflowOutcomeCounts(success=1)


def test_variation_construction_error_is_raised_for_an_entry_step_that_is_not_navigate() -> None:
    # A fault-named variation needs to rewrite the entry step's URL — if the entry step isn't
    # a navigate action (shouldn't happen for a real artifact, but this is a real guard, not
    # an assumed invariant), construction must fail loudly, not silently proceed unfaulted.
    from cua.evals.reliability import _apply_fault_to_entry_step
    from cua.surface.protocol import ClickAction, TargetDescriptor, TargetSignal

    spec = _spec("wf-a").model_copy(
        update={
            "steps": [
                StepSpec(
                    index=0,
                    action_template=ClickAction(
                        target=TargetDescriptor(
                            label="x",
                            signals=[
                                TargetSignal(kind="dom_id", value="x", robustness_rank=0),
                                TargetSignal(
                                    kind="role_and_text", value="button:", robustness_rank=1
                                ),
                            ],
                        )
                    ),
                    checkpoint=_spec("wf-a").steps[0].checkpoint,
                )
            ]
        }
    )
    with pytest.raises(VariationConstructionError):
        _apply_fault_to_entry_step(spec, "validation_error")
