"""Typed input/output models for the three assistant-facing MCP tools (spec EXT-1,
`contracts/mcp-tools.md`, `data-model.md`). These are the only shapes an AI assistant ever
sees — never a raw `CapabilitySpec`/`ReplayResult`/`InterventionRequest`, so a change to an
internal model can never silently change this external contract."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cua.artifact.models import ParamType
from cua.replay.executor import DriftWarning


class WorkflowInputSummary(BaseModel):
    """One declared input parameter, as shown to an assistant (never a value — only the
    shape)."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: ParamType
    required: bool
    secret: bool
    description: str


class WorkflowSummary(BaseModel):
    """One approved workflow's assistant-visible identity (spec FR-001). A draft-only
    workflow never produces one of these."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: int
    description: str
    inputs: list[WorkflowInputSummary] = Field(default_factory=list)


class ListWorkflowsResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    workflows: list[WorkflowSummary] = Field(default_factory=list)


class ReplayWorkflowRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    params: dict[str, str] = Field(default_factory=dict)


ReplayWorkflowStatus = Literal[
    "success", "business_outcome", "hard_failure", "busy", "needs_human", "refused"
]


class ReplayWorkflowResult(BaseModel):
    """Discriminated by `status` (spec FR-002, `contracts/mcp-tools.md`). Exactly one group
    of the optional fields below is populated, matching `status`."""

    model_config = ConfigDict(frozen=True)

    status: ReplayWorkflowStatus
    # success
    outputs: dict[str, str] | None = None
    drift_warnings: list[DriftWarning] | None = None
    # business_outcome
    code: str | None = None
    description: str | None = None
    # hard_failure
    failed_step_index: int | None = None
    expected: str | None = None
    observed: str | None = None
    error: str | None = None
    # needs_human
    run_id: str | None = None
    console_url: str | None = None
    # refused
    refusal_reason: str | None = None


class GetRunReportRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str


GetRunReportStatus = Literal[
    "success", "business_outcome", "hard_failure", "needs_human", "unknown"
]


class GetRunReportResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    status: GetRunReportStatus
    redacted_field_count: int | None = None
    result_summary: dict[str, str] | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    console_url: str | None = None


__all__ = [
    "GetRunReportRequest",
    "GetRunReportResult",
    "GetRunReportStatus",
    "ListWorkflowsResult",
    "ReplayWorkflowRequest",
    "ReplayWorkflowResult",
    "ReplayWorkflowStatus",
    "WorkflowInputSummary",
    "WorkflowSummary",
]
