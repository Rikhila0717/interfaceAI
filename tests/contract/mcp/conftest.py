"""Shared fixtures for the MCP contract tests (spec EXT-1, `contracts/mcp-tools.md`). Builds
a real `MCPServer` (via `cua.mcp_server.server.build_server`) wired to a temporary
`capabilities/`/`evidence/` pair with a small, deliberately simple set of saved workflows —
and drives it through the real MCP wire protocol via the SDK's in-memory transport, never by
calling `cua.mcp_server.tools` functions directly (that's what `tests/unit/` is for)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mcp.client._memory import InMemoryTransport
from mcp.client.session import ClientSession
from mcp.server.mcpserver import MCPServer

from cua.artifact.models import CapabilitySpec as _CapabilitySpec
from cua.artifact.models import (
    Checkpoint,
    CheckpointCondition,
    InputParamSpec,
    OutcomeSignature,
    ReviewState,
    StepSpec,
)
from cua.artifact.store import FilesystemArtifactStore
from cua.mcp_server.server import build_server
from cua.mcp_server.tools import BuildAdapter
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)

BASE_URL = "http://x.invalid/"

_MEMBER_ID_FIELD = TargetDescriptor(
    label="Member ID",
    signals=[
        TargetSignal(kind="dom_id", value="memberIdField", robustness_rank=0),
        TargetSignal(kind="accessible_name", value="Member ID", robustness_rank=1),
    ],
)

_SUBMIT_BUTTON = TargetDescriptor(
    label="Submit",
    signals=[
        TargetSignal(kind="dom_id", value="submitBtn", robustness_rank=0),
        TargetSignal(kind="accessible_name", value="Submit", robustness_rank=1),
    ],
)


def _observation(url: str, *, value: str = "") -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=[
            ObservedElement(
                role="textbox",
                accessible_name="Member ID",
                bounds=BoundingBox(x=0, y=0, width=10, height=10),
                attributes={"id": "memberIdField", "value": value},
            ),
            ObservedElement(
                role="button",
                accessible_name="Submit",
                bounds=BoundingBox(x=0, y=0, width=10, height=10),
                attributes={"id": "submitBtn"},
            ),
        ],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


class SuccessAdapter:
    """A step that types `member_id` into a field and verifies it stuck — always succeeds."""

    def __init__(self) -> None:
        self.acted: list[Action] = []
        self._value = ""

    def observe(self) -> Observation:
        return _observation(f"{BASE_URL}confirm", value=self._value)

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        if isinstance(action, TypeAction):
            self._value = action.value
        return ActionResult(
            action=action, succeeded=True, post_observation=self.observe()
        )


class NotFoundAdapter:
    """The field never updates — the step's checkpoint never matches, but the resulting URL
    matches a declared known outcome, so this resolves to a business outcome, not a failure."""

    def observe(self) -> Observation:
        return _observation(f"{BASE_URL}not-found")

    def act(self, action: Action) -> ActionResult:
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


class StuckAdapter:
    """The field never updates and the resulting URL matches no known outcome and no
    recovery policy — an unrecoverable condition with nowhere to go but a human."""

    def observe(self) -> Observation:
        return _observation(f"{BASE_URL}stuck")

    def act(self, action: Action) -> ActionResult:
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


def adapter_factory(adapter: object) -> BuildAdapter:
    """Wrap an already-constructed fake adapter into a `BuildAdapter` that always hands it
    back — the production factory launches a real browser per call; tests don't need a new
    one each time."""

    @contextmanager
    def factory(evidence: object, lease_store: object, run_id: str) -> Iterator[object]:
        del evidence, lease_store, run_id
        yield adapter

    return factory  # type: ignore[return-value]


def _lookup_member_balance_spec() -> _CapabilitySpec:
    checkpoint = Checkpoint(
        description="member ID entered",
        condition=CheckpointCondition(
            kind="field_value_equals", target_label="Member ID", value="{member_id}"
        ),
    )
    step = StepSpec(
        index=0,
        action_template=TypeAction(target=_MEMBER_ID_FIELD, value="{member_id}"),
        checkpoint=checkpoint,
    )
    return _CapabilitySpec(
        name="lookup-member-balance",
        version=1,
        schema_version="1.0",
        content_hash="h",
        review_state=ReviewState.APPROVED,
        source_application="mock",
        source_application_version="1.0",
        goal_description="Look up a member's balance by ID.",
        steps=[step],
        input_parameters=[
            InputParamSpec(name="member_id", type="string", required=True, secret=False),
            InputParamSpec(name="pin", type="string", required=False, secret=True),
        ],
        success_condition=checkpoint,
        known_outcomes=[
            OutcomeSignature(
                code="NOT_FOUND",
                description="no such member",
                detection=CheckpointCondition(kind="url_matches", value="not-found"),
            )
        ],
        created_at=datetime.now(UTC),
    )


def _draft_workflow_spec() -> _CapabilitySpec:
    checkpoint = Checkpoint(
        description="draft step", condition=CheckpointCondition(kind="url_matches", value="x")
    )
    step = StepSpec(
        index=0,
        action_template=TypeAction(target=_MEMBER_ID_FIELD, value="x"),
        checkpoint=checkpoint,
    )
    return _CapabilitySpec(
        name="unreleased-workflow",
        version=1,
        schema_version="1.0",
        content_hash="h",
        review_state=ReviewState.DRAFT,
        source_application="mock",
        source_application_version="1.0",
        goal_description="Not yet approved.",
        steps=[step],
        success_condition=checkpoint,
        created_at=datetime.now(UTC),
    )


def _risky_unconfirmed_spec() -> _CapabilitySpec:
    checkpoint = Checkpoint(
        description="submitted", condition=CheckpointCondition(kind="url_matches", value="/confirm")
    )
    step = StepSpec(
        index=0,
        action_template=ClickAction(target=_SUBMIT_BUTTON),
        checkpoint=checkpoint,
        human_confirmed_when_recorded=False,
    )
    return _CapabilitySpec(
        name="close-account",
        version=1,
        schema_version="1.0",
        content_hash="h",
        review_state=ReviewState.APPROVED,
        source_application="mock",
        source_application_version="1.0",
        goal_description="Close an account (risky, never confirmed when recorded).",
        steps=[step],
        success_condition=checkpoint,
        created_at=datetime.now(UTC),
    )


@pytest.fixture
def capabilities_dir(tmp_path: Path) -> Path:
    store = FilesystemArtifactStore(base_dir=tmp_path / "capabilities")
    for spec in (_lookup_member_balance_spec(), _draft_workflow_spec(), _risky_unconfirmed_spec()):
        store.save(spec)
    return tmp_path / "capabilities"


@pytest.fixture
def evidence_dir(tmp_path: Path) -> Path:
    path = tmp_path / "evidence"
    path.mkdir()
    return path


@pytest.fixture
def allowlist() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


def make_server(
    *,
    capabilities_dir: Path,
    evidence_dir: Path,
    allowlist: AllowlistConfig,
    build_adapter: BuildAdapter,
) -> MCPServer:
    return build_server(
        capabilities_dir=capabilities_dir,
        evidence_dir=evidence_dir,
        allowlist=allowlist,
        build_adapter=build_adapter,
    )


@asynccontextmanager
async def connected_session(server: MCPServer) -> AsyncIterator[ClientSession]:
    """Drive `server` through the real MCP wire protocol, in-memory — no subprocess, no
    network, exactly per the plan's "SDK's in-memory client session" instruction."""
    async with InMemoryTransport(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


__all__ = [
    "BASE_URL",
    "NotFoundAdapter",
    "StuckAdapter",
    "SuccessAdapter",
    "adapter_factory",
    "connected_session",
    "make_server",
]
