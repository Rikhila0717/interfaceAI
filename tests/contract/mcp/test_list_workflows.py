"""Contract test for the `list_workflows` MCP tool (spec FR-001, FR-005;
`contracts/mcp-tools.md`). Drives the real server through the real MCP wire protocol —
pins the tool's name, its (empty) input schema, and its output shape, and proves a
draft-only workflow is genuinely absent, not merely flagged."""

from __future__ import annotations

from pathlib import Path

from cua.policy.models import AllowlistConfig

from .conftest import SuccessAdapter, adapter_factory, connected_session, make_server


async def test_tool_is_registered_with_the_exact_contract_name(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = make_server(
        capabilities_dir=capabilities_dir,
        evidence_dir=evidence_dir,
        allowlist=allowlist,
        build_adapter=adapter_factory(SuccessAdapter()),
    )

    async with connected_session(server) as session:
        tools = await session.list_tools()

    names = {tool.name for tool in tools.tools}
    assert {"list_workflows", "replay_workflow", "get_run_report"} <= names


async def test_list_workflows_input_schema_takes_no_arguments(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = make_server(
        capabilities_dir=capabilities_dir,
        evidence_dir=evidence_dir,
        allowlist=allowlist,
        build_adapter=adapter_factory(SuccessAdapter()),
    )

    async with connected_session(server) as session:
        tools = await session.list_tools()

    (tool,) = [t for t in tools.tools if t.name == "list_workflows"]
    assert tool.input_schema.get("properties", {}) == {}


async def test_only_the_approved_workflow_is_listed_with_its_typed_inputs(
    capabilities_dir: Path, evidence_dir: Path, allowlist: AllowlistConfig
) -> None:
    server = make_server(
        capabilities_dir=capabilities_dir,
        evidence_dir=evidence_dir,
        allowlist=allowlist,
        build_adapter=adapter_factory(SuccessAdapter()),
    )

    async with connected_session(server) as session:
        result = await session.call_tool("list_workflows", {})

    assert result.is_error is False
    names = {workflow["name"] for workflow in result.structured_content["workflows"]}
    # Three fixture workflows exist (conftest.py); only the approved one is visible — the
    # draft ("unreleased-workflow") and the risky-unconfirmed one are both APPROVED in this
    # fixture set too, so both are expected; only the DRAFT one must be absent.
    assert "lookup-member-balance" in names
    assert "close-account" in names
    assert "unreleased-workflow" not in names

    (member_lookup,) = [
        w for w in result.structured_content["workflows"] if w["name"] == "lookup-member-balance"
    ]
    inputs_by_name = {i["name"]: i for i in member_lookup["inputs"]}
    assert inputs_by_name["member_id"] == {
        "name": "member_id",
        "type": "string",
        "required": True,
        "secret": False,
        "description": "",
    }
    assert inputs_by_name["pin"]["secret"] is True
