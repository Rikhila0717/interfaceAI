"""Unit test (not a contract test — calls `cua.mcp_server.tools` directly): a secret-flagged
input parameter supplied to `replay_workflow` is refused before any browser action, and the
refusal never echoes the supplied value (spec FR-007, FR-008)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    InputParamSpec,
    ReviewState,
    StepSpec,
)
from cua.artifact.store import FilesystemArtifactStore
from cua.mcp_server.models import ReplayWorkflowRequest
from cua.mcp_server.tools import replay_workflow
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import (
    Action,
    ActionResult,
    Observation,
    SurfaceAdapter,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)


class _NeverCalledAdapter:
    """If `replay_workflow` ever reaches this, the refusal did not happen before a browser
    action — the test must fail loudly, not silently pass on an adapter that happens to be
    harmless."""

    def observe(self) -> Observation:
        raise AssertionError("observe() must never be called for a refused request")

    def act(self, action: Action) -> ActionResult:
        raise AssertionError("act() must never be called for a refused request")


@contextmanager
def _never_called_adapter_factory(*args: object, **kwargs: object) -> Iterator[SurfaceAdapter]:
    del args, kwargs
    yield _NeverCalledAdapter()


def _spec_with_a_secret_param() -> CapabilitySpec:
    target = TargetDescriptor(
        label="PIN",
        signals=[
            TargetSignal(kind="dom_id", value="pinField", robustness_rank=0),
            TargetSignal(kind="accessible_name", value="PIN", robustness_rank=1),
        ],
    )
    checkpoint = Checkpoint(
        description="pin entered", condition=CheckpointCondition(kind="url_matches", value="x")
    )
    step = StepSpec(
        index=0, action_template=TypeAction(target=target, value="{pin}"), checkpoint=checkpoint
    )
    return CapabilitySpec(
        name="verify-pin",
        version=1,
        schema_version="1.0",
        content_hash="h",
        review_state=ReviewState.APPROVED,
        source_application="mock",
        source_application_version="1.0",
        goal_description="Verify a member's PIN.",
        steps=[step],
        input_parameters=[InputParamSpec(name="pin", type="string", secret=True)],
        success_condition=checkpoint,
        created_at=datetime.now(UTC),
    )


def test_secret_param_is_refused_before_any_browser_action(tmp_path: Path) -> None:
    store = FilesystemArtifactStore(base_dir=tmp_path / "capabilities")
    store.save(_spec_with_a_secret_param())
    policy = AllowlistConfig(entries=[AllowlistEntry(url_pattern="http://x.invalid/*")])

    result = replay_workflow(
        ReplayWorkflowRequest(name="verify-pin", params={"pin": "1234"}),
        store=store,
        policy=policy,
        evidence_base_dir=tmp_path / "evidence",
        build_adapter=_never_called_adapter_factory,
    )

    assert result.status == "refused"
    assert result.refusal_reason is not None
    assert "pin" in result.refusal_reason
    assert "1234" not in result.refusal_reason
    assert "1234" not in result.model_dump_json()
