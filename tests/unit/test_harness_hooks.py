"""Unit tests for `harness/hooks.py`'s `HookChain` (spec EXT-5a, User Story 2): ascending-
priority execution order, registration-order tie-break at equal priority, a `Deny` blocking
the action in both a discovery and a replay context, a raised exception treated as `Deny`
(fail-closed), and a newly-registered no-op hook changing neither existing order nor
requiring a loop/executor edit."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from cua.artifact.models import CapabilitySpec, Checkpoint, CheckpointCondition, StepSpec
from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.discovery.loop import run_discovery
from cua.evidence.writer import EvidenceWriter
from cua.harness.hooks import (
    AUDIT_LOG_PRIORITY,
    REDACTION_PRIORITY,
    SAFETY_PRIORITY,
    Allow,
    AuditLogHook,
    Deny,
    HookChain,
    HookContext,
    RedactionHook,
    SafetyHook,
    build_default_hook_chain,
)
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ReplayHardFailure, ReplaySuccess, replay_capability
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
)

BASE_URL = "http://localhost:8000/"


def _context(step_index: int = 0) -> HookContext:
    return HookContext(run_id="r1", mode="discovery", step_index=step_index, current_url=BASE_URL)


def _target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Next",
        signals=[
            TargetSignal(kind="accessible_name", value="Next", robustness_rank=0),
            TargetSignal(kind="dom_id", value="nextBtn", robustness_rank=1),
        ],
    )


class RecordingHook:
    """A hook that records when it ran, for order assertions."""

    def __init__(self, name: str, priority: int, calls: list[str]) -> None:
        self.name = name
        self.priority = priority
        self._calls = calls

    def pre(self, action: Action, context: HookContext) -> Allow | Deny:
        del action, context
        self._calls.append(self.name)
        return Allow()

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        del action, result, context
        self._calls.append(self.name)


class DenyAllHook:
    name = "deny_all"
    priority = 1

    def pre(self, action: Action, context: HookContext) -> Allow | Deny:
        del action, context
        return Deny(reason="deny_all: no action may proceed")

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        del action, result, context


class RaisingHook:
    name = "raising"
    priority = 2

    def pre(self, action: Action, context: HookContext) -> Allow | Deny:
        del action, context
        raise RuntimeError("boom")

    def post(self, action: Action, result: ActionResult | None, context: HookContext) -> None:
        del action, result, context
        raise RuntimeError("boom in post")


def test_run_pre_runs_hooks_in_ascending_priority_order() -> None:
    calls: list[str] = []
    chain = HookChain()
    chain.register(RecordingHook("third", 30, calls))
    chain.register(RecordingHook("first", 0, calls))
    chain.register(RecordingHook("second", 10, calls))

    decision = chain.run_pre(ClickAction(target=_target()), _context())

    assert isinstance(decision, Allow)
    assert calls == ["first", "second", "third"]


def test_run_post_runs_hooks_in_ascending_priority_order() -> None:
    calls: list[str] = []
    chain = HookChain()
    chain.register(RecordingHook("third", 30, calls))
    chain.register(RecordingHook("first", 0, calls))
    chain.register(RecordingHook("second", 10, calls))
    action = ClickAction(target=_target())
    result = ActionResult(action=action, succeeded=True, post_observation=_observation())

    chain.run_post(action, result, _context())

    assert calls == ["first", "second", "third"]


def test_equal_priority_hooks_run_in_registration_order() -> None:
    calls: list[str] = []
    chain = HookChain()
    chain.register(RecordingHook("registered-first", 5, calls))
    chain.register(RecordingHook("registered-second", 5, calls))

    chain.run_pre(ClickAction(target=_target()), _context())

    assert calls == ["registered-first", "registered-second"]


def test_built_in_hooks_have_fixed_ascending_priorities() -> None:
    chain = build_default_hook_chain(policy=_policy(), evidence=None)
    ordered = chain._ordered()  # noqa: SLF001 - whitebox check of the fixed built-in order
    assert [h.name for h in ordered] == ["safety", "redaction", "audit_log"]
    assert [h.priority for h in ordered] == [
        SAFETY_PRIORITY,
        REDACTION_PRIORITY,
        AUDIT_LOG_PRIORITY,
    ]


def test_a_deny_stops_evaluation_and_wins() -> None:
    chain = HookChain()
    calls: list[str] = []
    chain.register(DenyAllHook())
    chain.register(RecordingHook("never-reached", 50, calls))

    decision = chain.run_pre(ClickAction(target=_target()), _context())

    assert isinstance(decision, Deny)
    assert calls == []


def test_a_raised_exception_in_pre_is_treated_as_deny() -> None:
    chain = HookChain()
    chain.register(RaisingHook())

    decision = chain.run_pre(ClickAction(target=_target()), _context())

    assert isinstance(decision, Deny)
    assert "raising" in decision.reason


def test_a_raised_exception_in_post_is_swallowed_not_propagated() -> None:
    chain = HookChain()
    chain.register(RaisingHook())
    action = ClickAction(target=_target())
    result = ActionResult(action=action, succeeded=True, post_observation=_observation())

    chain.run_post(action, result, _context())  # must not raise


def test_safety_hook_denies_outside_the_allowlist() -> None:
    hook = SafetyHook(policy=_policy())
    other_url_action = ClickAction(target=_target())

    decision = hook.pre(
        other_url_action,
        HookContext(run_id="r", mode="discovery", step_index=0, current_url="http://evil.test/"),
    )

    assert isinstance(decision, Deny)


def test_audit_log_hook_is_a_noop_with_no_evidence_writer() -> None:
    hook = AuditLogHook(evidence=None)
    action = ClickAction(target=_target())
    result = ActionResult(action=action, succeeded=True, post_observation=_observation())

    hook.post(action, result, _context())  # must not raise


def test_redaction_hook_never_blocks() -> None:
    hook = RedactionHook()
    decision = hook.pre(ClickAction(target=_target()), _context())
    assert isinstance(decision, Allow)


def _observation() -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=BASE_URL,
        elements=[],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


def _policy() -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{BASE_URL}*")])


_NEXT_BUTTON = ObservedElement(
    role="button",
    accessible_name="Next",
    bounds=BoundingBox(x=0, y=0, width=10, height=10),
    attributes={"id": "nextBtn"},
)


class _AlwaysProgressingAdapter:
    """Elements include `_NEXT_BUTTON` so `replay/resolver.py::resolve()` can match
    `_target()` (replay tests) while discovery tests (which build actions with a target
    directly, never via `resolve()`) are unaffected by its presence."""

    def __init__(self) -> None:
        self._count = 0
        self.acted: list[Action] = []

    def observe(self) -> Observation:
        self._count += 1
        return Observation(
            run_id="r",
            step_index=0,
            url=BASE_URL,
            elements=[_NEXT_BUTTON],
            screenshot_ref="",
            state_hash=f"s{self._count}",
            captured_at=datetime.now(UTC),
        )

    def act(self, action: Action) -> ActionResult:
        self.acted.append(action)
        return ActionResult(action=action, succeeded=True, post_observation=self.observe())


class _ClicksOnceThenFinishesLLM:
    def __init__(self) -> None:
        self._calls = 0

    def decide(
        self, *, goal: str, elements: object, screenshot_bytes: bytes, history_summary: str
    ) -> DiscoveryTurn:
        del goal, elements, screenshot_bytes, history_summary
        self._calls += 1
        if self._calls > 1:
            return FinishDecision(output_sources={}, observed_values={}, summary="done")
        return ActionDecision(
            action=ClickAction(target=_target()), reasoning="go", expected_postcondition="moved"
        )


def test_deny_all_hook_blocks_discovery_with_zero_loop_edits(tmp_path: Path) -> None:
    chain = build_default_hook_chain(policy=_policy(), evidence=None)
    chain.register(DenyAllHook())
    adapter = _AlwaysProgressingAdapter()

    run = run_discovery(
        goal="do a thing",
        target_entry_point=BASE_URL,
        run_id="r1",
        adapter=adapter,
        llm_client=_ClicksOnceThenFinishesLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r1"),
        policy=_policy(),
        hook_chain=chain,
    )

    assert run.stop_reason == "policy_refused"
    assert adapter.acted == []


def _replay_spec() -> CapabilitySpec:
    step = StepSpec(
        index=0,
        action_template=ClickAction(target=_target()),
        checkpoint=Checkpoint(
            description="moved on",
            condition=CheckpointCondition(kind="url_matches", value=BASE_URL),
        ),
    )
    return CapabilitySpec(
        name="click-next",
        version=1,
        schema_version="1.0",
        content_hash="h",
        source_application="app",
        source_application_version="1.0",
        goal_description="g",
        steps=[step],
        success_condition=step.checkpoint,
        created_at=datetime.now(UTC),
    )


def test_deny_all_hook_blocks_replay_with_zero_executor_edits() -> None:
    chain = build_default_hook_chain(policy=_policy(), evidence=None)
    chain.register(DenyAllHook())
    adapter = _AlwaysProgressingAdapter()

    result = replay_capability(
        _replay_spec(), parameters={}, adapter=adapter, policy=_policy(), hook_chain=chain
    )

    assert isinstance(result, ReplayHardFailure)
    assert adapter.acted == []


def test_benign_new_hook_changes_nothing_about_a_successful_discovery_run(
    tmp_path: Path,
) -> None:
    calls: list[str] = []
    chain = build_default_hook_chain(policy=_policy(), evidence=None)
    chain.register(RecordingHook("benign", 999, calls))
    adapter = _AlwaysProgressingAdapter()

    run = run_discovery(
        goal="do a thing",
        target_entry_point=BASE_URL,
        run_id="r2",
        adapter=adapter,
        llm_client=_ClicksOnceThenFinishesLLM(),
        evidence=EvidenceWriter(tmp_path, run_id="r2"),
        policy=_policy(),
        hook_chain=chain,
    )

    assert run.stop_reason == "goal_reached"
    assert len(adapter.acted) == 2  # the initial navigate + the one click
    assert calls  # the benign hook did run, just never changed the outcome


def test_benign_new_hook_changes_nothing_about_a_successful_replay() -> None:
    calls: list[str] = []
    chain = build_default_hook_chain(policy=_policy(), evidence=None)
    chain.register(RecordingHook("benign", 999, calls))
    adapter = _AlwaysProgressingAdapter()

    result = replay_capability(
        _replay_spec(), parameters={}, adapter=adapter, policy=_policy(), hook_chain=chain
    )

    assert isinstance(result, ReplaySuccess)
    assert calls
