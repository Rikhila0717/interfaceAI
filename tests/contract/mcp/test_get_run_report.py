"""Contract test for the `get_run_report` MCP tool (spec FR-003, FR-009;
`contracts/mcp-tools.md`). Tool input is untrusted by construction, so the invalid-pattern
and path-traversal cases are as load-bearing as the happy path."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from cua.control.lease import LeaseStore
from cua.control.models import InterventionRequest
from cua.policy.models import AllowlistConfig
from cua.surface.protocol import BoundingBox, Observation, ObservedElement

from .conftest import SuccessAdapter, adapter_factory, connected_session, make_server


def _server(capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig) -> MCPServer:
    return make_server(
        capabilities_dir=capabilities_dir,
        evidence_dir=evidence_dir,
        allowlist=allowlist,
        build_adapter=adapter_factory(SuccessAdapter()),
    )


async def test_malformed_run_id_is_refused_before_touching_the_filesystem(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist)

    async with connected_session(server) as session:
        result = await session.call_tool("get_run_report", {"run_id": "../../etc/passwd"})

    assert result.is_error is False
    assert result.structured_content["status"] == "unknown"


async def test_well_formed_but_unknown_run_id_is_reported_unknown(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = _server(capabilities_dir, evidence_dir, allowlist)

    async with connected_session(server) as session:
        result = await session.call_tool("get_run_report", {"run_id": "replay-deadbeef"})

    assert result.structured_content["status"] == "unknown"


async def test_a_completed_run_reports_its_result_and_evidence_refs(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    run_dir = evidence_dir / "runs" / "replay-aaaaaaaa"
    run_dir.mkdir(parents=True)
    (run_dir / "result.json").write_text(
        json.dumps({"status": "success", "outputs": {"balance": "4,231.09"}}),
        encoding="utf-8",
    )
    (run_dir / "log.jsonl").write_text("{}\n", encoding="utf-8")
    server = _server(capabilities_dir, evidence_dir, allowlist)

    async with connected_session(server) as session:
        result = await session.call_tool("get_run_report", {"run_id": "replay-aaaaaaaa"})

    content = result.structured_content
    assert content["status"] == "success"
    assert content["console_url"] is None
    assert any("result.json" in ref for ref in content["evidence_refs"])
    assert any("log.jsonl" in ref for ref in content["evidence_refs"])


async def test_a_run_with_an_open_intervention_reports_needs_human_and_a_console_url(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    run_id = "replay-bbbbbbbb"
    lease_store = LeaseStore(evidence_dir)
    lease_store.init_lease(run_id)
    observation = Observation(
        run_id=run_id,
        step_index=0,
        url="http://x.invalid/stuck",
        elements=[
            ObservedElement(
                role="button",
                bounds=BoundingBox(x=0, y=0, width=1, height=1),
                attributes={},
            )
        ],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )
    lease_store.raise_intervention(
        InterventionRequest(
            run_id=run_id,
            capability_name_or_goal="close-account",
            step_index=0,
            observation=observation,
            reason="unrecoverable_condition",
            reason_detail="stuck",
            raised_at=datetime.now(UTC),
        ),
        pre_handoff_observation_ref="",
    )
    server = _server(capabilities_dir, evidence_dir, allowlist)

    async with connected_session(server) as session:
        result = await session.call_tool("get_run_report", {"run_id": run_id})

    content = result.structured_content
    assert content["status"] == "needs_human"
    assert content["console_url"] == f"http://127.0.0.1:8100/interventions/{run_id}"
