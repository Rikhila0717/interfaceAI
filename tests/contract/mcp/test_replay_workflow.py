"""Contract test for the `replay_workflow` MCP tool (spec FR-002, FR-004, FR-006, FR-007,
FR-008, FR-009, FR-010, FR-011; `contracts/mcp-tools.md`). Covers every documented result
shape: `success`, `business_outcome`, `hard_failure`, `busy`, `needs_human`, and every
`refused` sub-case — pinned through the real MCP wire protocol, not by calling
`cua.mcp_server.tools.replay_workflow` directly."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from cua.control.lease import LeaseStore
from cua.control.run_lock import try_acquire_run_lock
from cua.policy.models import AllowlistConfig

from .conftest import (
    NotFoundAdapter,
    StuckAdapter,
    SuccessAdapter,
    adapter_factory,
    connected_session,
    make_server,
)


def _server(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig, adapter: object
) -> MCPServer:
    return make_server(
        capabilities_dir=capabilities_dir,
        evidence_dir=evidence_dir,
        allowlist=allowlist,
        build_adapter=adapter_factory(adapter),
    )


async def test_success(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow", {"name": "lookup-member-balance", "params": {"member_id": "12345"}}
        )

    assert result.is_error is False
    assert result.structured_content["status"] == "success"


async def test_business_outcome(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, NotFoundAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow", {"name": "lookup-member-balance", "params": {"member_id": "99999"}}
        )

    content = result.structured_content
    assert content["status"] == "business_outcome"
    assert content["code"] == "NOT_FOUND"


async def test_hard_failure_via_unconfirmed_risky_step(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool("replay_workflow", {"name": "close-account", "params": {}})

    content = result.structured_content
    assert content["status"] == "hard_failure"
    assert "risky" in content["error"]


async def test_busy_when_the_run_lock_is_already_held(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())
    try_acquire_run_lock(evidence_dir, run_id="replay-ffffffff")

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow", {"name": "lookup-member-balance", "params": {"member_id": "1"}}
        )

    assert result.structured_content["status"] == "busy"


async def test_needs_human_when_the_run_gets_stuck(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, StuckAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow", {"name": "lookup-member-balance", "params": {"member_id": "1"}}
        )

    content = result.structured_content
    assert content["status"] == "needs_human"
    run_id = content["run_id"]
    assert content["console_url"] == f"http://127.0.0.1:8100/interventions/{run_id}"

    # Clean up the still-blocked background thread so it doesn't leak past this test.
    lease_store = LeaseStore(evidence_dir)
    deadline = time.monotonic() + 2.0
    while lease_store.get_intervention(run_id) is None and time.monotonic() < deadline:
        time.sleep(0.01)
    lease_store.fail(run_id, note="test cleanup")
    for thread in threading.enumerate():
        if thread.daemon and thread is not threading.current_thread():
            thread.join(timeout=2.0)


async def test_refused_unknown_workflow(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow", {"name": "does-not-exist", "params": {}}
        )

    content = result.structured_content
    assert content["status"] == "refused"
    assert "does-not-exist" in content["refusal_reason"]


async def test_refused_draft_workflow_is_indistinguishable_from_unknown(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        draft_result = await session.call_tool(
            "replay_workflow", {"name": "unreleased-workflow", "params": {}}
        )
        unknown_result = await session.call_tool(
            "replay_workflow", {"name": "totally-made-up-name", "params": {}}
        )

    assert draft_result.structured_content["status"] == "refused"
    assert unknown_result.structured_content["status"] == "refused"
    assert draft_result.structured_content["refusal_reason"] == unknown_result.structured_content[
        "refusal_reason"
    ].replace("totally-made-up-name", "unreleased-workflow")


async def test_refused_missing_required_param(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow", {"name": "lookup-member-balance", "params": {}}
        )

    content = result.structured_content
    assert content["status"] == "refused"
    assert "member_id" in content["refusal_reason"]


async def test_refused_param_not_declared_on_the_workflow(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow",
            {
                "name": "lookup-member-balance",
                "params": {"member_id": "1", "not_a_real_param": "x"},
            },
        )

    content = result.structured_content
    assert content["status"] == "refused"
    assert "not_a_real_param" in content["refusal_reason"]


async def test_refused_secret_param_is_never_accepted_or_echoed(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist, SuccessAdapter())

    async with connected_session(server) as session:
        result = await session.call_tool(
            "replay_workflow",
            {"name": "lookup-member-balance", "params": {"member_id": "1", "pin": "0000"}},
        )

    content = result.structured_content
    assert content["status"] == "refused"
    assert "pin" in content["refusal_reason"]
    assert "0000" not in content["refusal_reason"]
    assert "0000" not in str(result.content)
