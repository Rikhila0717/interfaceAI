"""Model-free reliability measurement across UI variations (spec EXT-4, FR-035-039;
research.md §6). `cua eval reliability` replays a chosen set of already-approved
`CapabilitySpec`s against a chosen set of named `UIVariation`s — no LLM, no discovery — each
variation a combination of an existing `InstitutionOverride` (relabeled controls/reordered
fields, R7.2) and/or an existing `mock_target.faults.FaultKind` (scoped via the mock server's
own `?fault=` session-cookie convention on the entry navigation), repeated N times each.
Reuses two already-proven mechanisms rather than building a third, parallel variation system
(Constitution IX). Imports only `replay/`/`mock_target/`/`artifact/` — never `discovery/` or
an LLM SDK (Constitution II), the same determinism-boundary guarantee this module's own
callers already rely on.

The matrix runner (`run_reliability_matrix`) owns the workflow × variation × repeat
iteration, construction/skip logic, and aggregation; it takes a caller-supplied `replay_fn`
so the actual browser/adapter lifecycle (owned by `cli/main.py`'s `eval reliability` command,
mirroring how `discover()`/`replay()`/`eval trajectory` already own theirs) never needs to be
imported here — the same seam `evals/trajectory.py` already establishes."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from cua.artifact.models import CapabilitySpec
from cua.artifact.override import InstitutionOverride, OverrideError, apply_override, find_override
from cua.evidence.redact import redact
from cua.mock_target.faults import VALID_FAULTS, FaultKind
from cua.replay.executor import (
    ReplayBusinessOutcome,
    ReplayResult,
    ReplaySuccess,
)
from cua.surface.protocol import NavigateAction

ReplayFn = Callable[[CapabilitySpec, InstitutionOverride | None, str], ReplayResult]
"""Given the (fault-applied) spec to replay, the institution override to merge onto it (if
any — `replay_capability()` itself applies it, never this module), and a run ID, return the
classified result. The real implementation (`cli/main.py`) launches a browser and calls
`replay_capability()`; tests supply a scripted fake — no Protocol needed, the shape is fixed
and small enough that a bare `Callable` carries it clearly."""


class UIVariation(BaseModel):
    """One named UI variation (data-model.md EXT-4): an `InstitutionOverride` name, a
    `FaultKind` name, or both combined — the literal cross-product this command was asked to
    try, never a broader implied claim (FR-039)."""

    model_config = ConfigDict(frozen=True)

    variation_id: str
    institution_override: str | None = None
    fault: FaultKind = "none"
    seed: int | None = None


class WorkflowOutcomeCounts(BaseModel):
    """Success/business-outcome/hard-failure tally (data-model.md EXT-4) — the same
    three-way classification `ReplayResult` already uses everywhere else in this codebase,
    never conflated (Constitution VI)."""

    model_config = ConfigDict(frozen=True)

    success: int = 0
    business_outcome: int = 0
    hard_failure: int = 0

    def with_result(self, result: ReplayResult) -> WorkflowOutcomeCounts:
        if isinstance(result, ReplaySuccess):
            return self.model_copy(update={"success": self.success + 1})
        if isinstance(result, ReplayBusinessOutcome):
            return self.model_copy(update={"business_outcome": self.business_outcome + 1})
        return self.model_copy(update={"hard_failure": self.hard_failure + 1})

    @property
    def total(self) -> int:
        return self.success + self.business_outcome + self.hard_failure


class ReliabilityReport(BaseModel):
    """The aggregate output of one `cua eval reliability` run (data-model.md EXT-4)."""

    model_config = ConfigDict(frozen=True)

    generated_at: datetime
    threshold: float
    repeats_per_combination: int
    workflows: list[str] = Field(default_factory=list)
    variations_tried: list[UIVariation] = Field(default_factory=list)
    overall: WorkflowOutcomeCounts = WorkflowOutcomeCounts()
    by_workflow: dict[str, WorkflowOutcomeCounts] = Field(default_factory=dict)
    by_variation: dict[str, WorkflowOutcomeCounts] = Field(default_factory=dict)
    overall_success_rate: float
    passed_threshold: bool


class VariationConstructionError(Exception):
    """A named variation could not be constructed against a given workflow — e.g. no
    registered `InstitutionOverride` file for this institution/workflow pair, or the
    workflow's entry step isn't a navigate action a fault query param can be appended to.
    Caught by `run_reliability_matrix` so the combination is skipped and never silently
    counted as attempted (FR-039's resolved Edge Case)."""


def parse_variation_token(token: str) -> UIVariation:
    """Parse one `--variation` token (contracts/cli-additions.md): an institution override
    name, a `FaultKind` name, or `institution:fault` combined. Disambiguated by checking
    membership in `VALID_FAULTS` — institution names are free text with no fixed enum, so a
    colon is the only unambiguous way to combine both in one token."""
    if ":" in token:
        institution_id, _, fault = token.partition(":")
        if fault not in VALID_FAULTS:
            raise ValueError(
                f"unknown fault {fault!r} in variation {token!r} "
                f"(expected one of {sorted(VALID_FAULTS)})"
            )
        return UIVariation(
            variation_id=f"{institution_id}+{fault}",
            institution_override=institution_id,
            fault=fault,  # type: ignore[arg-type]
        )
    if token in VALID_FAULTS:
        return UIVariation(variation_id=token, fault=token)  # type: ignore[arg-type]
    return UIVariation(variation_id=token, institution_override=token)


def _apply_fault_to_entry_step(spec: CapabilitySpec, fault: FaultKind) -> CapabilitySpec:
    """Scope `fault` to this replay's session via the mock server's existing `?fault=` query
    convention (`mock_target/app.py::_resolve_fault` persists it per session cookie on the
    first request) — only the entry step's URL needs it. `fault="none"` is a no-op, never
    appending a redundant, visible `?fault=none`."""
    if fault == "none":
        return spec
    entry = spec.steps[0]
    action = entry.action_template
    if not isinstance(action, NavigateAction):
        raise VariationConstructionError(
            f"cannot apply fault {fault!r}: {spec.name!r}'s entry step is not a navigate action"
        )
    separator = "&" if "?" in action.url else "?"
    new_action = action.model_copy(update={"url": f"{action.url}{separator}fault={fault}"})
    new_entry = entry.model_copy(update={"action_template": new_action})
    return spec.model_copy(update={"steps": [new_entry, *spec.steps[1:]]})


def _construct_variant(
    spec: CapabilitySpec, variation: UIVariation, *, capabilities_dir: Path
) -> tuple[CapabilitySpec, InstitutionOverride | None]:
    """Build the (fault-applied spec, override) pair `replay_fn` needs for one (workflow,
    variation) combination. Raises `VariationConstructionError` if it cannot be built —
    callers must skip the combination, never guess a substitute."""
    override: InstitutionOverride | None = None
    if variation.institution_override is not None:
        override = find_override(
            capabilities_dir, name=spec.name, institution_id=variation.institution_override
        )
        if override is None:
            raise VariationConstructionError(
                f"no registered override {variation.institution_override!r} for "
                f"workflow {spec.name!r}"
            )
        try:
            # Validated eagerly (even though `replay_capability()` applies it again itself)
            # so an override that doesn't actually apply to this spec is caught here, as a
            # skipped combination, not as a confusing failure deep inside replay.
            apply_override(spec, override)
        except OverrideError as exc:
            raise VariationConstructionError(str(exc)) from exc
    faulted = _apply_fault_to_entry_step(spec, variation.fault)
    return faulted, override


def run_reliability_matrix(
    *,
    workflows: list[CapabilitySpec],
    variations: list[UIVariation],
    repeats: int,
    threshold: float,
    capabilities_dir: Path,
    replay_fn: ReplayFn,
) -> ReliabilityReport:
    """Replay every workflow against every variation, `repeats` times each (spec EXT-4).
    `(success + business_outcome) / total` is the success-rate denominator — a business
    outcome is a classified, expected resolution, not a failure (Constitution VI: never
    conflate the two); only a hard failure counts against reliability."""
    overall = WorkflowOutcomeCounts()
    by_workflow: dict[str, WorkflowOutcomeCounts] = {}
    by_variation: dict[str, WorkflowOutcomeCounts] = {}
    tried_variation_ids: dict[str, UIVariation] = {}

    for spec in workflows:
        workflow_counts = by_workflow.get(spec.name, WorkflowOutcomeCounts())
        for variation in variations:
            try:
                faulted_spec, override = _construct_variant(
                    spec, variation, capabilities_dir=capabilities_dir
                )
            except VariationConstructionError:
                continue
            tried_variation_ids[variation.variation_id] = variation
            variation_counts = by_variation.get(variation.variation_id, WorkflowOutcomeCounts())
            for repeat_index in range(repeats):
                run_id = f"reliability-{spec.name}-{variation.variation_id}-{repeat_index}"
                result = replay_fn(faulted_spec, override, run_id)
                overall = overall.with_result(result)
                workflow_counts = workflow_counts.with_result(result)
                variation_counts = variation_counts.with_result(result)
            by_variation[variation.variation_id] = variation_counts
        by_workflow[spec.name] = workflow_counts

    overall_success_rate = (
        (overall.success + overall.business_outcome) / overall.total if overall.total else 0.0
    )
    # Preserve the caller's original `--variation` ordering, not dict-insertion order.
    variations_tried = [v for v in variations if v.variation_id in tried_variation_ids]

    return ReliabilityReport(
        generated_at=datetime.now(UTC),
        threshold=threshold,
        repeats_per_combination=repeats,
        workflows=[spec.name for spec in workflows],
        variations_tried=variations_tried,
        overall=overall,
        by_workflow=by_workflow,
        by_variation=by_variation,
        overall_success_rate=overall_success_rate,
        passed_threshold=overall_success_rate >= threshold,
    )


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40] or "reliability"


def _counts_row(name: str, counts: WorkflowOutcomeCounts) -> str:
    return f"| {name} | {counts.success} | {counts.business_outcome} | {counts.hard_failure} |"


def _render_markdown(report: ReliabilityReport) -> str:
    tried = ", ".join(v.variation_id for v in report.variations_tried) or "(none)"
    lines = [
        "# Reliability Report",
        "",
        f"- Generated at: {report.generated_at.isoformat()}",
        f"- Threshold: {report.threshold}",
        f"- Repeats per combination: {report.repeats_per_combination}",
        f"- Workflows: {', '.join(report.workflows)}",
        f"- Variations tried: {tried}",
        f"- Overall success rate: {report.overall_success_rate:.2f}",
        f"- Passed threshold: {report.passed_threshold}",
        "",
        "## Overall",
        "",
        "| success | business_outcome | hard_failure |",
        "| --- | --- | --- |",
        f"| {report.overall.success} | {report.overall.business_outcome} | "
        f"{report.overall.hard_failure} |",
        "",
        "## By workflow",
        "",
        "| workflow | success | business_outcome | hard_failure |",
        "| --- | --- | --- | --- |",
    ]
    for name, counts in sorted(report.by_workflow.items()):
        lines.append(_counts_row(name, counts))
    lines += [
        "",
        "## By variation",
        "",
        "| variation | success | business_outcome | hard_failure |",
        "| --- | --- | --- | --- |",
    ]
    for name, counts in sorted(report.by_variation.items()):
        lines.append(_counts_row(name, counts))
    return "\n".join(lines) + "\n"


def write_reliability_report(report: ReliabilityReport, out_dir: Path) -> tuple[Path, Path]:
    """Write `report` as both JSON and Markdown under `out_dir`, passed through `redact()`
    first like every other evidence write (Constitution V)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = report.generated_at.strftime("%Y%m%dT%H%M%SZ")
    base = f"reliability-{_slugify('-'.join(report.workflows))}-{stamp}"

    json_path = out_dir / f"{base}.json"
    payload = redact(report.model_dump(mode="json"))
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=False), encoding="utf-8")

    md_path = out_dir / f"{base}.md"
    md_path.write_text(redact(_render_markdown(report)), encoding="utf-8")

    return json_path, md_path


__all__ = [
    "ReplayFn",
    "UIVariation",
    "WorkflowOutcomeCounts",
    "ReliabilityReport",
    "VariationConstructionError",
    "parse_variation_token",
    "run_reliability_matrix",
    "write_reliability_report",
]
