"""Discovery run → draft `CapabilitySpec` distillation (spec FR-002.8, FR-049). The artifact
keeps only what's needed to replay — ordered steps, per-step checkpoints, ranked target
signals, declared outputs — never the model's raw decision transcript or full observation
history (spec FR-006: "decoupled from the raw model transcript")."""

from __future__ import annotations

from datetime import UTC, datetime

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    InputParamSpec,
    OutputFieldSpec,
    StepSpec,
)
from cua.artifact.store import ArtifactStore
from cua.discovery.loop import DiscoveryDecision, DiscoveryRun
from cua.evidence.redact import register_secret_value
from cua.surface.protocol import (
    Action,
    KeyPressAction,
    NavigateAction,
    Observation,
    SelectAction,
    TypeAction,
)

ARTIFACT_SCHEMA_VERSION = "1.0"


def distill(
    *,
    run: DiscoveryRun,
    name: str,
    source_application: str,
    source_application_version: str,
    input_parameters: list[InputParamSpec] | None = None,
    outputs: list[OutputFieldSpec] | None = None,
    parameter_bindings: dict[str, str] | None = None,
    store: ArtifactStore,
) -> CapabilitySpec:
    """Build and save a new draft `CapabilitySpec` version from a successful discovery run.

    `outputs`, if given, lets the caller override type/description per output name; any
    field left with `source=None` is auto-filled from `run.declared_output_sources` by
    name. If omitted entirely, one `OutputFieldSpec` is built per declared output,
    correctly `source`-wired, with no caller involvement needed (this is the common case).

    `parameter_bindings` maps a declared `input_parameters` name to the literal value the
    model actually typed for it during this run (the operator, reviewing the run, is who
    knows this correlation — it isn't inferred). Every step whose action-template value
    exactly matches a binding gets that literal replaced with a `"{name}"` reference before
    the artifact is ever saved, so a parameter declared `secret: true` never has its value
    written into the artifact (spec FR-031: "artifacts MUST reference secrets symbolically
    rather than containing their values") — this covers the ARTIFACT. `replay/executor.py`
    separately resolves secret values from the environment at replay time, so they never
    appear in *replay* evidence either. What this does NOT cover: evidence already written
    live during THIS discovery run, before distillation happens — by the time an operator
    declares a binding here, `run_discovery()` may already have flushed the literal to
    `evidence/runs/<run_id>/`. Closing that requires declaring secret fields *before* the
    run starts (a future `cua discover --secret-field` flag) so `run_discovery()` can
    register them for redaction from the very first write. Recorded as a known, deliberate
    gap — see `/REPORT.md` Cuts — not a silent one: this function registers each secret
    binding for redaction too, but only for any writes that happen *after* this point in the
    same process.

    Always creates a new version under `name` (FR-049) — the store never overwrites an
    existing version in place, and an existing approved version keeps serving replay
    requests until this new draft is separately approved.

    Raises `ValueError` if the run did not reach its goal, or recorded zero decisions —
    there is nothing meaningful to replay in either case.
    """
    if run.stop_reason != "goal_reached":
        raise ValueError(
            "Cannot distill a discovery run that did not reach its goal "
            f"(stop_reason={run.stop_reason!r})"
        )
    if not run.decisions:
        raise ValueError("Cannot distill a discovery run with zero recorded decisions")

    bindings = parameter_bindings or {}
    secret_names = {p.name for p in (input_parameters or []) if p.secret}
    for param_name, literal in bindings.items():
        if param_name in secret_names:
            register_secret_value(literal)

    steps = [_entry_step(run.target_entry_point)] + [
        _step_from_decision(decision, bindings, index=position)
        for position, decision in enumerate(run.decisions, start=1)
    ]
    final_decision = run.decisions[-1]
    final_observation = final_decision.post_observation
    success_condition = Checkpoint(
        description=run.finish_summary or "Goal achieved",
        condition=_checkpoint_condition_for(
            final_decision.chosen_action, final_decision.observation, final_observation
        ),
    )

    version = store.next_version(name)
    spec = CapabilitySpec(
        name=name,
        version=version,
        schema_version=ARTIFACT_SCHEMA_VERSION,
        content_hash="",  # recomputed by store.save() from canonical content
        source_application=source_application,
        source_application_version=source_application_version,
        goal_description=run.goal,
        steps=steps,
        input_parameters=input_parameters or [],
        outputs=_resolve_outputs(run, outputs),
        success_condition=success_condition,
        created_at=datetime.now(UTC),
    )
    store.save(spec)
    return store.load(name, version)


def _resolve_outputs(
    run: DiscoveryRun, overrides: list[OutputFieldSpec] | None
) -> list[OutputFieldSpec]:
    if overrides is not None:
        return [
            spec
            if spec.source is not None
            else spec.model_copy(update={"source": run.declared_output_sources.get(spec.name)})
            for spec in overrides
        ]
    return [
        OutputFieldSpec(
            name=output_name,
            type="string",
            description=(
                f"Captured by discovery run "
                f"(observed at discovery time: {run.declared_output_values.get(output_name, '')!r})"
            ),
            source=source,
        )
        for output_name, source in run.declared_output_sources.items()
    ]


def _entry_step(target_entry_point: str) -> StepSpec:
    """The deterministic first step every discovery run takes (spec FR-001) — navigate to
    the given entry point — is performed by `run_discovery()` *before* its decision loop
    starts, so it was never recorded as a `DiscoveryDecision` and, before this, was silently
    absent from every distilled artifact: replay had no step telling it where to start,
    leaving the adapter at a blank page. Every artifact now begins with this step."""
    return StepSpec(
        index=0,
        action_template=NavigateAction(url=target_entry_point),
        checkpoint=Checkpoint(
            description=f"Reached the entry point ({target_entry_point}).",
            condition=CheckpointCondition(kind="url_matches", value=target_entry_point),
        ),
    )


def _step_from_decision(
    decision: DiscoveryDecision, bindings: dict[str, str], *, index: int
) -> StepSpec:
    """Derive one step's checkpoint from the model's stated expected postcondition (the
    human-readable description — research.md: "the reasoning and expected post-condition
    become the recorded checkpoint") plus a mechanically-derived structural condition.
    `index` is this step's position in the distilled artifact — the entry step (index 0,
    above) shifts every recorded decision's own `step_index` by one.

    The structural condition is chosen per action kind (see `_checkpoint_condition_for`)
    rather than always `url_matches(post_action_url)`: on a `<frameset>`-based app the
    top-level URL never changes at all, so a `url_matches` checkpoint built that way is
    trivially always true and never actually verifies anything (previously a documented Cut
    — see `/REPORT.md` "Determinism & error handling" and git history for the concrete
    consequence this had: a `validation_error`-faulted replay reported `success` even though
    the confirmation screen never rendered). Target resolution, authorization, and output
    extraction were already fully real regardless of this checkpoint weakness.

    The structural condition is built from the *parameterized* action, not the raw one
    (spec EXT-3, data-model.md) — `_checkpoint_condition_for`'s `field_value_equals` branch
    reads `action.value` directly, so a `TypeAction` bound to `{member_id}` must already carry
    that placeholder, not the discovery-time literal, or `replay/executor.py::
    _substitute_condition()` (which only replaces a `{name}` placeholder it finds, never a
    bare literal) would check every subsequent replay's field value against the *original*
    run's typed value forever, regardless of what was actually supplied for this invocation.
    """
    parameterized_action = _parameterize_action(decision.chosen_action, bindings)
    return StepSpec(
        index=index,
        action_template=parameterized_action,
        checkpoint=Checkpoint(
            description=decision.expected_postcondition or decision.reasoning,
            condition=_checkpoint_condition_for(
                parameterized_action, decision.observation, decision.post_observation
            ),
        ),
        human_confirmed_when_recorded=decision.human_confirmed,
    )


def _checkpoint_condition_for(
    action: Action, before: Observation, after: Observation
) -> CheckpointCondition:
    """The real per-action-kind checkpoint signal: `field_value_equals` for `type`/`select`
    (the target's own new value is the ground truth), `url_matches` for `navigate` (the
    top-level URL genuinely changes), and otherwise the most distinctive text that appeared
    on screen only after the action — a real content-based signal that catches a validation
    error or an access-denied page failing to advance, unlike a URL that a frameset app never
    changes. Falls back to `url_matches` only if no new text is found at all."""
    if isinstance(action, (TypeAction, SelectAction)):
        return CheckpointCondition(kind="field_value_equals", value=action.value)
    if isinstance(action, NavigateAction):
        return CheckpointCondition(kind="url_matches", value=after.url)
    new_text = _distinctive_new_text(before, after)
    if new_text is not None:
        return CheckpointCondition(kind="text_present", value=new_text)
    return CheckpointCondition(kind="url_matches", value=after.url)


def _distinctive_new_text(before: Observation, after: Observation) -> str | None:
    """The longest element text present after the action but absent before it — a page- and
    content-specific fingerprint (e.g. "Sub-Account Confirmed", an inline validation error)
    rather than an address-bar URL that a `<frameset>` app never updates. `None` if the
    action produced no new element text at all (e.g. a `read`)."""
    before_texts = {element.attributes.get("text", "") for element in before.elements}
    before_texts.discard("")
    candidates = [
        text
        for element in after.elements
        if (text := element.attributes.get("text", "")) and text not in before_texts
    ]
    return max(candidates, key=len) if candidates else None


def _parameterize_action(action: Action, bindings: dict[str, str]) -> Action:
    """Replace a literal value in `action` with its declared parameter's `{name}` reference
    wherever it exactly matches one of `bindings` (parameter name -> the literal value typed
    for it during this discovery run). Only exact full-value matches are parameterized — a
    real, working mechanism scoped to what the caller explicitly declares, not automatic
    value correlation across the whole run."""
    if not bindings:
        return action
    if isinstance(action, TypeAction) and action.value in bindings.values():
        return action.model_copy(update={"value": f"{{{_name_for(bindings, action.value)}}}"})
    if isinstance(action, SelectAction) and action.value in bindings.values():
        return action.model_copy(update={"value": f"{{{_name_for(bindings, action.value)}}}"})
    if isinstance(action, NavigateAction) and action.url in bindings.values():
        return action.model_copy(update={"url": f"{{{_name_for(bindings, action.url)}}}"})
    if isinstance(action, KeyPressAction) and action.value in bindings.values():
        return action.model_copy(update={"value": f"{{{_name_for(bindings, action.value)}}}"})
    return action


def _name_for(bindings: dict[str, str], literal: str) -> str:
    return next(name for name, value in bindings.items() if value == literal)


__all__ = ["distill", "ARTIFACT_SCHEMA_VERSION"]
