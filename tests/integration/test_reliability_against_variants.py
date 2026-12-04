"""Integration test (spec EXT-4, FR-035-039, User Story 7): `run_reliability_matrix()` — the
function `cua eval reliability` wraps — against ≥2 approved workflows × ≥2 variations ×
≥2 repeats, driven by a REAL `replay_fn` that launches a real browser against the real, live
mock legacy console (mirroring `tests/integration/test_replay_faults.py`'s pattern), never a
scripted fake (that's what `tests/unit/test_reliability_report.py` is for). Includes one run
with a threshold set above the measured rate to force `passed_threshold is False` (FR-038).
No model access — this exercises `replay/`/`mock_target/`, which never reach `discovery/` or
an LLM SDK (Constitution II)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn
import yaml
from playwright.sync_api import Browser, sync_playwright

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    ReviewState,
    StepSpec,
)
from cua.artifact.override import InstitutionOverride
from cua.evals.reliability import (
    WorkflowOutcomeCounts,
    parse_variation_token,
    run_reliability_matrix,
    write_reliability_report,
)
from cua.mock_target.app import create_app
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ReplayResult, replay_capability
from cua.surface.playwright_adapter import PlaywrightAdapter
from cua.surface.protocol import (
    ClickAction,
    NavigateAction,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)

MEMBER_ID = "12345"
MEMBER_NAME = "Jordan Rivera"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def live_server_url() -> Iterator[str]:
    port = _free_port()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "mock console server did not start in time"

    yield f"http://127.0.0.1:{port}/"

    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(headless=True)
        yield instance
        instance.close()


def _policy(base_url: str) -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{base_url}*")])


def _member_field() -> TargetDescriptor:
    return TargetDescriptor(
        label="Member ID field",
        frame_path=["contentFrame"],
        signals=[
            TargetSignal(kind="role_and_text", value="textbox:", robustness_rank=0),
            TargetSignal(kind="css_fallback", value="[name='memberId']", robustness_rank=1),
        ],
    )


def _search_button() -> TargetDescriptor:
    return TargetDescriptor(
        label="Search button",
        frame_path=["contentFrame"],
        signals=[
            TargetSignal(kind="accessible_name", value="Search", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="button:", robustness_rank=1),
        ],
    )


def _search_spec(name: str, base_url: str) -> CapabilitySpec:
    """A real, approved search-and-view-detail workflow (same shape as
    `test_replay_faults.py`'s `_search_spec`, duplicated here rather than shared — no
    `tests/integration/conftest.py` exists in this repo for these tests to share fixtures
    through). Declares no `known_outcomes`, so a `no_such_member` fault genuinely resolves to
    a hard failure, not a classified business outcome — the deterministic failure mode this
    test's threshold assertions rely on."""
    steps = [
        StepSpec(
            index=0,
            action_template=NavigateAction(url=base_url),
            checkpoint=Checkpoint(
                description="search page loaded",
                condition=CheckpointCondition(kind="text_present", value="Member ID:"),
            ),
        ),
        StepSpec(
            index=1,
            action_template=TypeAction(target=_member_field(), value=MEMBER_ID),
            checkpoint=Checkpoint(
                description="member id entered",
                condition=CheckpointCondition(kind="field_value_equals", value=MEMBER_ID),
            ),
        ),
        StepSpec(
            index=2,
            action_template=ClickAction(target=_search_button()),
            checkpoint=Checkpoint(
                description="member detail shown",
                condition=CheckpointCondition(kind="text_present", value=MEMBER_NAME),
            ),
        ),
    ]
    return CapabilitySpec(
        name=name,
        version=1,
        schema_version="1.0",
        content_hash="test",
        review_state=ReviewState.APPROVED,
        source_application="mock-legacy-cu-console",
        source_application_version="variant_a@1.0",
        goal_description=f"Search for member {MEMBER_ID} ({name}).",
        steps=steps,
        success_condition=steps[-1].checkpoint,
        created_at=datetime.now(UTC),
    )


def _adapter(browser: Browser, run_id: str) -> PlaywrightAdapter:
    context = browser.new_context()
    page = context.new_page()
    return PlaywrightAdapter(page, run_id=run_id, screenshot_dir=None)


def test_reliability_matrix_against_two_workflows_two_variations_two_repeats(
    live_server_url: str, browser: Browser, tmp_path: Path
) -> None:
    workflow_a = _search_spec("search-member-a", live_server_url)
    workflow_b = _search_spec("search-member-b", live_server_url)

    capabilities_dir = tmp_path / "capabilities"
    override_dir = capabilities_dir / workflow_a.name / "overrides"
    override_dir.mkdir(parents=True)
    # A deliberately no-op override (no target/checkpoint patches) — this test exercises the
    # construction-and-apply PATH for an institution-named variation, not a genuinely
    # different institution's content (R7.2's own cross-institution limitation — a second
    # institution must serve the same host:port as the first, see /REPORT.md — is orthogonal
    # to what this test is measuring).
    (override_dir / "variant_b.yaml").write_text(
        yaml.safe_dump(
            InstitutionOverride(
                applies_to_name=workflow_a.name, institution_id="variant_b"
            ).model_dump(mode="json")
        ),
        encoding="utf-8",
    )

    variations = [parse_variation_token("variant_b"), parse_variation_token("no_such_member")]

    def real_replay(spec: CapabilitySpec, override: object, run_id: str) -> ReplayResult:
        adapter = _adapter(browser, run_id)
        return replay_capability(
            spec,
            parameters={},
            adapter=adapter,
            policy=_policy(live_server_url),
            institution_override=override,  # type: ignore[arg-type]
        )

    report = run_reliability_matrix(
        workflows=[workflow_a, workflow_b],
        variations=variations,
        repeats=2,
        threshold=0.0,
        capabilities_dir=capabilities_dir,
        replay_fn=real_replay,
    )

    # variant_b: only constructible for workflow_a (the only one with a registered override)
    # — still counted as "tried" overall, per FR-039's resolved Edge Case.
    assert {v.variation_id for v in report.variations_tried} == {"variant_b", "no_such_member"}
    assert report.workflows == ["search-member-a", "search-member-b"]

    # variant_b's no-op override changes nothing observable — the flow replays exactly as
    # recorded and succeeds, for both repeats, on the one workflow it was constructible for.
    assert report.by_variation["variant_b"] == WorkflowOutcomeCounts(success=2)

    # no_such_member genuinely changes the live page's content, and this spec declares no
    # known_outcome for it — a real, deterministic hard failure, for both workflows.
    assert report.by_variation["no_such_member"] == WorkflowOutcomeCounts(hard_failure=4)

    assert report.overall == WorkflowOutcomeCounts(success=2, hard_failure=4)
    assert report.overall_success_rate == pytest.approx(2 / 6)
    assert report.passed_threshold is True  # threshold 0.0

    json_path, md_path = write_reliability_report(report, tmp_path / "evals")
    assert json_path.is_file()
    assert md_path.is_file()
    assert "search-member-a" in md_path.read_text(encoding="utf-8")


def test_a_threshold_above_the_measured_rate_forces_a_non_zero_exit_signal(
    live_server_url: str, browser: Browser, tmp_path: Path
) -> None:
    workflow = _search_spec("search-member-threshold", live_server_url)

    def real_replay(spec: CapabilitySpec, override: object, run_id: str) -> ReplayResult:
        del override
        adapter = _adapter(browser, run_id)
        return replay_capability(
            spec, parameters={}, adapter=adapter, policy=_policy(live_server_url)
        )

    report = run_reliability_matrix(
        workflows=[workflow],
        variations=[parse_variation_token("no_such_member")],
        repeats=2,
        threshold=1.0,  # strictly above the measured rate (0.0 — every repeat hard-fails)
        capabilities_dir=tmp_path / "capabilities",
        replay_fn=real_replay,
    )

    assert report.overall_success_rate == 0.0
    assert report.passed_threshold is False
