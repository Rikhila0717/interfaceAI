"""Assembles the three assistant-facing tools (`cua.mcp_server.tools`) behind one `MCPServer`
instance (spec EXT-1). The only module in this package that imports the `mcp` SDK — the tool
functions themselves stay SDK-independent and directly unit-testable (`tools.py`).

Note on the SDK's naming: the plan named this "the FastMCP high-level API." The installed
`mcp` package (2.x) renamed that class from `FastMCP` to `MCPServer` — same decorator-based,
typed, high-level API the plan asked for, just renamed upstream after the plan was written.
Recorded here rather than silently diverging from the plan without a trace."""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

from cua.artifact.store import ArtifactStore, FilesystemArtifactStore
from cua.mcp_server.models import (
    GetRunReportRequest,
    GetRunReportResult,
    ListWorkflowsResult,
    ReplayWorkflowRequest,
    ReplayWorkflowResult,
)
from cua.mcp_server.tools import (
    BuildAdapter,
    get_run_report,
    list_workflows,
    playwright_adapter_factory,
    replay_workflow,
)
from cua.policy.models import AllowlistConfig

DEFAULT_CONSOLE_BASE_URL = "http://127.0.0.1:8100"


def build_server(
    *,
    capabilities_dir: Path,
    evidence_dir: Path,
    allowlist: AllowlistConfig,
    store: ArtifactStore | None = None,
    build_adapter: BuildAdapter = playwright_adapter_factory,
    console_base_url: str = DEFAULT_CONSOLE_BASE_URL,
) -> MCPServer:
    """Construct the MCP server. `store`/`build_adapter` are overridable purely for tests —
    production always uses the real `FilesystemArtifactStore` and a real Playwright browser
    (the defaults)."""
    resolved_store = (
        store if store is not None else FilesystemArtifactStore(base_dir=capabilities_dir)
    )
    server = MCPServer(
        "cua",
        title="Computer-Use Automation System",
        description=(
            "Replay approved back-office automation workflows. Draft workflows are never "
            "visible here; this surface cannot discover new ones, approve drafts, or change "
            "the allowlist or any safety setting."
        ),
    )

    @server.tool(name="list_workflows")
    def list_workflows_tool() -> ListWorkflowsResult:
        """List approved workflows with their names, descriptions, and typed inputs."""
        return list_workflows(resolved_store)

    @server.tool(name="replay_workflow")
    def replay_workflow_tool(
        name: str, params: dict[str, str] | None = None
    ) -> ReplayWorkflowResult:
        """Run an approved workflow by name with the given non-secret input values."""
        return replay_workflow(
            ReplayWorkflowRequest(name=name, params=params or {}),
            store=resolved_store,
            policy=allowlist,
            evidence_base_dir=evidence_dir,
            build_adapter=build_adapter,
            console_base_url=console_base_url,
        )

    @server.tool(name="get_run_report")
    def get_run_report_tool(run_id: str) -> GetRunReportResult:
        """Fetch the report of any earlier run by its run ID."""
        return get_run_report(GetRunReportRequest(run_id=run_id), evidence_base_dir=evidence_dir)

    return server


__all__ = ["DEFAULT_CONSOLE_BASE_URL", "build_server"]
