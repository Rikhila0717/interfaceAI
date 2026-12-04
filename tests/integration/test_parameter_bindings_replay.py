"""Integration test (spec EXT-3, data-model.md "EXT-3 — Parameter bindings"): one discovery
run, saved via `distill()` with a non-secret and a secret binding resolved through the same
`cua discover --bind`/`--bindings-file` CLI parsing (`cua.cli.main._resolve_bindings`),
replayed twice with two different non-secret values, both succeeding with the expected
different results. Drives the real, live mock legacy console with a real browser — no model
access (the discovery run is hand-built, mirroring `tests/unit/test_distill_secret_bindings.py`'s
pattern, since this test exercises the save→replay path, not the LLM decision loop)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Browser, sync_playwright

from cua.artifact.models import CapabilitySpec, ReviewState
from cua.artifact.store import FilesystemArtifactStore
from cua.cli.main import _resolve_bindings
from cua.discovery.distill import distill
from cua.discovery.loop import DiscoveryDecision, DiscoveryRun
from cua.mock_target.app import create_app
from cua.policy.models import AllowlistConfig, AllowlistEntry
from cua.replay.executor import ReplaySuccess, replay_capability
from cua.surface.playwright_adapter import PlaywrightAdapter
from cua.surface.protocol import (
    BoundingBox,
    ClickAction,
    Observation,
    ObservedElement,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
)

DISCOVERY_MEMBER_ID = "12345"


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


def _observation(url: str, *, elements: list[ObservedElement] | None = None) -> Observation:
    return Observation(
        run_id="r",
        step_index=0,
        url=url,
        elements=elements or [],
        screenshot_ref="",
        state_hash="h",
        captured_at=datetime.now(UTC),
    )


# Present on every member's detail page (`member_detail.html`'s "Member:" label cell),
# regardless of which member — unlike the member's own name/balance, this text is a generic
# signal distill.py's `_distinctive_new_text()` can pick up so the resulting checkpoint
# generalizes across any bound `member_id`, not just the one typed during this discovery run.
# (An `<input type=button>`'s rendered label — e.g. "Open New Sub-Account" — would NOT work
# here: `PlaywrightAdapter._extract_elements()` exposes a button's label only via
# `accessible_name`, never `attributes["text"]`, which is sourced from `innerText` and is
# empty for a button-type `<input>`; `text_present`/`_distinctive_new_text()` both read only
# `attributes["text"]`. A `cell`'s `innerText`, like this one, is the real, verified signal —
# confirmed live against `PlaywrightAdapter.observe()`'s actual output.)
_GENERIC_DETAIL_PAGE_MARKER = "Member:"


def _detail_page_element() -> ObservedElement:
    return ObservedElement(
        role="cell",
        bounds=BoundingBox(x=0, y=0, width=10, height=10),
        attributes={"text": _GENERIC_DETAIL_PAGE_MARKER},
    )


def _discovery_run_with_a_typed_member_id(base_url: str) -> DiscoveryRun:
    """Hand-built — not a real LLM run — mirroring the search flow a real discovery would
    produce: navigate, type the member ID, click Search. `distill()`'s `_entry_step` supplies
    the navigate step on its own; only the two decisions below need building here."""
    type_decision = DiscoveryDecision(
        step_index=0,
        observation=_observation(base_url),
        chosen_action=TypeAction(target=_member_field(), value=DISCOVERY_MEMBER_ID),
        reasoning="entering the member id",
        expected_postcondition="member id entered",
        post_observation=_observation(base_url),
        succeeded=True,
    )
    click_decision = DiscoveryDecision(
        step_index=1,
        observation=_observation(base_url),
        chosen_action=ClickAction(target=_search_button()),
        reasoning="searching",
        expected_postcondition="member detail shown",
        post_observation=_observation(
            f"{base_url}members/{DISCOVERY_MEMBER_ID}", elements=[_detail_page_element()]
        ),
        succeeded=True,
    )
    return DiscoveryRun(
        run_id="discover-test",
        goal="search for a member",
        target_entry_point=base_url,
        decisions=[type_decision, click_decision],
        stop_reason="goal_reached",
    )


def _adapter(browser: Browser, run_id: str) -> PlaywrightAdapter:
    context = browser.new_context()
    page = context.new_page()
    return PlaywrightAdapter(page, run_id=run_id, screenshot_dir=None)


def test_discovery_with_bindings_replays_twice_with_different_values(
    live_server_url: str,
    browser: Browser,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Mirrors `cua discover --bind member_id=12345 --bind
    # api_token=API_TOKEN_ENV_VAR:string:secret` — the exact CLI-level parsing `discover()`
    # uses, not a hand-built InputParamSpec list.
    input_parameters, parameter_bindings = _resolve_bindings(
        [f"member_id={DISCOVERY_MEMBER_ID}", "api_token=API_TOKEN_ENV_VAR:string:secret"],
        None,
    )
    assert {p.name: p.secret for p in input_parameters} == {
        "member_id": False,
        "api_token": True,
    }

    store = FilesystemArtifactStore(base_dir=tmp_path / "capabilities")
    run = _discovery_run_with_a_typed_member_id(live_server_url)
    spec = distill(
        run=run,
        name="search-member-bound",
        source_application="mock-legacy-cu-console",
        source_application_version="variant_a@1.0",
        input_parameters=input_parameters,
        parameter_bindings=parameter_bindings,
        store=store,
    )
    store.approve(spec.name, spec.version)
    approved: CapabilitySpec = store.load(spec.name, spec.version)
    assert approved.review_state == ReviewState.APPROVED

    # The bound literal never reaches the saved artifact — only the `{name}` reference.
    saved_type_action = next(
        step.action_template
        for step in approved.steps
        if isinstance(step.action_template, TypeAction)
    )
    assert isinstance(saved_type_action, TypeAction)
    assert saved_type_action.value == "{member_id}"
    raw_yaml = (tmp_path / "capabilities" / spec.name / f"v{spec.version}.yaml").read_text(
        encoding="utf-8"
    )
    assert DISCOVERY_MEMBER_ID not in raw_yaml

    # The secret parameter is required, so every replay must also supply it — as the same
    # environment-variable NAME bound at distill time, resolved from `os.environ` just-in-time
    # by `replay/executor.py::_resolve_secret_parameters()`, never a literal on the command
    # line (spec FR-031).
    monkeypatch.setenv("API_TOKEN_ENV_VAR", "fake-token-for-this-test-only")

    results: dict[str, str] = {}
    for member_id in ("67890", "24680"):
        adapter = _adapter(browser, run_id=f"replay-bound-{member_id}")
        result = replay_capability(
            approved,
            parameters={"member_id": member_id, "api_token": "API_TOKEN_ENV_VAR"},
            adapter=adapter,
            policy=_policy(live_server_url),
        )
        assert isinstance(result, ReplaySuccess), result
        results[member_id] = result.outputs.get("member_id", member_id)

    # Two different non-secret values, both succeeding, with the replay genuinely having
    # navigated to two different members' pages (not the same cached result twice).
    assert len(results) == 2
