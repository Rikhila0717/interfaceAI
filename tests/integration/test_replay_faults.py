"""Integration test (T037, spec R3.6-R3.8): deterministic replay against the real, live mock
legacy console, exercising every one of the six injected faults. No network beyond
`127.0.0.1` and no model access — this is `replay/`, which never reaches `google.genai`
(Constitution Principle II). Each fault must resolve to exactly one of
success/business_outcome/hard_failure; never an unclassified exception escapes
`replay_capability()`."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
import uvicorn
from playwright.sync_api import Browser, sync_playwright

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    OutcomeSignature,
    ReviewState,
    StepSpec,
)
from cua.mock_target.app import create_app
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import (
    ReplayBusinessOutcome,
    ReplayHardFailure,
    ReplaySuccess,
    replay_capability,
)
from cua.surface.playwright_adapter import PlaywrightAdapter
from cua.surface.protocol import (
    ClickAction,
    NavigateAction,
    SelectAction,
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
    """A real `uvicorn` server for the mock console, running in a background thread — the
    integration test drives it with a real browser over real HTTP, not a `TestClient`."""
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


def _adapter(browser: Browser, run_id: str) -> PlaywrightAdapter:
    # A fresh browser context per test isolates cookies, so each test's fault-injection
    # session is independent of every other test's.
    context = browser.new_context()
    page = context.new_page()
    return PlaywrightAdapter(page, run_id=run_id, screenshot_dir=None)


def _policy(base_url: str) -> AllowlistConfig:
    return AllowlistConfig(entries=[AllowlistEntry(url_pattern=f"{base_url}*")])


def _member_field() -> TargetDescriptor:
    # The search page has two elements named "memberId" (FR-044: deliberately duplicated,
    # non-unique field names) — a hidden mirror field plus the visible text input. The
    # visible textbox is the only element of role "textbox" on this page, so `role_and_text`
    # is the reliable signal here; `css_fallback` on `[name='memberId']` would match both the
    # hidden and visible field live (Playwright's raw CSS locator doesn't filter by
    # visibility), so it is ranked as the fallback, not the primary signal.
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


def _search_spec(base_url: str) -> CapabilitySpec:
    """Search for `MEMBER_ID` and land on the member detail page — the flow every one of
    no_such_member / permission_denied / expired_session / slow_load exercises (each either
    completes it normally or diverts to a declared known outcome)."""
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
        name="search-member",
        version=1,
        schema_version="1.0",
        content_hash="test",
        source_application="mock-legacy-cu-console",
        source_application_version="variant_a@1.0",
        goal_description="Search for a member and view their detail page.",
        steps=steps,
        success_condition=steps[-1].checkpoint,
        known_outcomes=[
            OutcomeSignature(
                code="NO_SUCH_MEMBER",
                description="No member matches the searched ID.",
                detection=CheckpointCondition(kind="text_present", value="No member found"),
            ),
            OutcomeSignature(
                code="PERMISSION_DENIED",
                description="The operator is not authorized to view this record.",
                detection=CheckpointCondition(kind="text_present", value="Access Denied"),
            ),
            OutcomeSignature(
                code="SESSION_EXPIRED",
                description="The operator session expired mid-flow.",
                detection=CheckpointCondition(kind="text_present", value="session has expired"),
            ),
        ],
        created_at=datetime.now(UTC),
    )


def _sub_account_spec(base_url: str, *, fault: str) -> CapabilitySpec:
    """Open a new sub-account for `MEMBER_ID` — the flow validation_error and
    unexpected_dialog exercise. Enters directly at the sub-account form (rather than via
    search) since this test targets fault handling on the submit step specifically; the
    multi-step search-driven discovery of this same flow is what produced the artifact
    committed under `/evidence/`."""
    entry_url = f"{base_url}members/{MEMBER_ID}/new-sub-account?fault={fault}"
    account_type = TargetDescriptor(
        label="Account type",
        signals=[
            TargetSignal(kind="css_fallback", value="[name='accountType']", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="combobox:", robustness_rank=1),
        ],
    )
    initial_deposit = TargetDescriptor(
        label="Initial deposit",
        signals=[
            TargetSignal(kind="css_fallback", value="[name='initialDeposit']", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="textbox:", robustness_rank=1),
        ],
    )
    nickname = TargetDescriptor(
        label="Nickname",
        signals=[
            TargetSignal(kind="css_fallback", value="[name='nickname']", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="textbox:", robustness_rank=1),
        ],
    )
    submit_button = TargetDescriptor(
        label="Submit button",
        signals=[
            TargetSignal(kind="accessible_name", value="Submit", robustness_rank=0),
            TargetSignal(kind="role_and_text", value="button:", robustness_rank=1),
        ],
    )
    steps = [
        StepSpec(
            index=0,
            action_template=NavigateAction(url=entry_url),
            checkpoint=Checkpoint(
                description="sub-account form loaded",
                condition=CheckpointCondition(kind="text_present", value="Open New Sub-Account"),
            ),
        ),
        StepSpec(
            index=1,
            action_template=SelectAction(target=account_type, value="savings"),
            checkpoint=Checkpoint(
                description="account type selected",
                condition=CheckpointCondition(kind="field_value_equals", value="savings"),
            ),
        ),
        StepSpec(
            index=2,
            action_template=TypeAction(target=initial_deposit, value="50.00"),
            checkpoint=Checkpoint(
                description="initial deposit entered",
                condition=CheckpointCondition(kind="field_value_equals", value="50.00"),
            ),
        ),
        StepSpec(
            index=3,
            action_template=TypeAction(target=nickname, value="Test Sub"),
            checkpoint=Checkpoint(
                description="nickname entered",
                condition=CheckpointCondition(kind="field_value_equals", value="Test Sub"),
            ),
        ),
        StepSpec(
            index=4,
            action_template=ClickAction(target=submit_button),
            checkpoint=Checkpoint(
                description="confirmation shown",
                condition=CheckpointCondition(kind="text_present", value="Sub-Account Confirmed"),
            ),
            # The Submit click is risky/irreversible (policy/risk.py) — an unattended replay
            # may only run it from an approved artifact where it was human-confirmed when
            # recorded (spec FR-030). This fixture stands in for that recorded, reviewed
            # artifact; `test_risky_step_refusal.py` is what exercises the gate itself.
            human_confirmed_when_recorded=True,
        ),
    ]
    return CapabilitySpec(
        name="open-sub-account",
        version=1,
        schema_version="1.0",
        content_hash="test",
        review_state=ReviewState.APPROVED,
        source_application="mock-legacy-cu-console",
        source_application_version="variant_a@1.0",
        goal_description="Open a new sub-account for a member.",
        steps=steps,
        success_condition=steps[-1].checkpoint,
        known_outcomes=[
            OutcomeSignature(
                code="VALIDATION_ERROR",
                description="The submitted sub-account form failed field validation.",
                detection=CheckpointCondition(kind="text_present", value="must be at least $25.00"),
            ),
        ],
        created_at=datetime.now(UTC),
    )


@pytest.mark.parametrize(
    "fault",
    ["none", "no_such_member", "permission_denied", "expired_session", "slow_load"],
)
def test_search_flow_resolves_to_exactly_one_replay_result_shape(
    live_server_url: str, browser: Browser, fault: str
) -> None:
    spec = _search_spec(f"{live_server_url}?fault={fault}")
    adapter = _adapter(browser, run_id=f"replay-search-{fault}")

    result = replay_capability(
        spec, parameters={}, adapter=adapter, policy=_policy(live_server_url)
    )

    assert isinstance(result, ReplaySuccess | ReplayBusinessOutcome | ReplayHardFailure)
    expected_outcome = {
        "no_such_member": "NO_SUCH_MEMBER",
        "permission_denied": "PERMISSION_DENIED",
        "expired_session": "SESSION_EXPIRED",
    }
    if fault in ("none", "slow_load"):
        assert isinstance(result, ReplaySuccess), result
    else:
        assert isinstance(result, ReplayBusinessOutcome), result
        assert result.code == expected_outcome[fault]


@pytest.mark.parametrize("fault", ["none", "validation_error", "unexpected_dialog"])
def test_sub_account_flow_resolves_to_exactly_one_replay_result_shape(
    live_server_url: str, browser: Browser, fault: str
) -> None:
    spec = _sub_account_spec(live_server_url, fault=fault)
    adapter = _adapter(browser, run_id=f"replay-subaccount-{fault}")

    result = replay_capability(
        spec, parameters={}, adapter=adapter, policy=_policy(live_server_url)
    )

    assert isinstance(result, ReplaySuccess | ReplayBusinessOutcome | ReplayHardFailure)
    if fault in ("none", "unexpected_dialog"):
        # Playwright auto-dismisses the native confirm() dialog when no handler is
        # registered — the flow completes normally either way (spec: replay must never
        # crash on an unexpected dialog, not that it must halt for one).
        assert isinstance(result, ReplaySuccess), result
    elif fault == "validation_error":
        assert isinstance(result, ReplayBusinessOutcome), result
        assert result.code == "VALIDATION_ERROR"
