"""`PlaywrightAdapter` crash detection, against a real (headless) browser and a real live page
— not a fake `SurfaceAdapter` (that's `tests/unit/test_replay_surface_unavailable.py`, which
covers `replay_capability()`'s reaction; this file covers the adapter's own detection logic).

Found live during a manual final-validation pass: a replay's `observe()` immediately after a
successful navigate returned `url="about:blank"`, zero elements, no exception anywhere.
`Page.is_closed()` stays `False` when a renderer crashes (the page object itself is still
there, it just can't render anything) — only Playwright's `crash` event actually reveals it,
and `_extract_elements()`'s per-role `except Exception: continue` was silently swallowing the
"ongoing and subsequent operations will throw" error Playwright's own docs promise on a
crashed page, producing a garbage empty `Observation` instead of a detected surface failure.

This test does not attempt to trigger a literal OS-level renderer crash (`chrome://crash` is
blocked from automated navigation as `net::ERR_ABORTED`; the CDP `Page.crash` command hangs
waiting for an acknowledgement that a genuinely crashed target can never send) — that
mechanism is Playwright's own, already-tested responsibility. What's actually under test here
is `PlaywrightAdapter`'s *reaction* once Playwright tells it a crash happened: the `crash`
event handler is really registered on a real `Page`, and `observe()` really raises
`SurfaceUnavailableError` once it fires — simulated by invoking the registered handler
directly, the same call Playwright itself would make."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, sync_playwright

from cua.surface.playwright_adapter import PlaywrightAdapter
from cua.surface.protocol import SurfaceUnavailableError


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(headless=True)
        yield instance
        instance.close()


def test_a_crashed_page_is_detected_and_raises_on_the_next_observe(browser: Browser) -> None:
    context = browser.new_context()
    page = context.new_page()
    page.goto("about:blank")
    adapter = PlaywrightAdapter(page, run_id="r1")

    # `observe()` works normally before any crash.
    adapter.observe()

    # Simulate Playwright firing the event it registered `_on_crash` for in `__init__` —
    # the real trigger mechanism (an actual OOM/renderer crash) is Playwright's own tested
    # responsibility, not something this test needs to reproduce to verify our reaction to it.
    adapter._on_crash(page)  # noqa: SLF001 - simulating Playwright's own event dispatch

    with pytest.raises(SurfaceUnavailableError):
        adapter.observe()

    context.close()


def test_the_crash_handler_is_actually_registered_on_the_real_page(browser: Browser) -> None:
    """Not just that calling `_on_crash` directly works (the test above) — that `__init__`
    really did wire it up via `page.on("crash", ...)`, so a genuine Playwright-fired crash
    event reaches it without any test-side simulation standing in for that wiring too."""
    context = browser.new_context()
    page = context.new_page()
    page.goto("about:blank")
    adapter = PlaywrightAdapter(page, run_id="r2")

    # Playwright's sync `Page` doesn't expose a public way to fire one of its own events for
    # testing; `_impl_obj` (the underlying async-implementation EventEmitter every sync
    # wrapper delegates to) does — the same dispatch path a genuine crash goes through,
    # unlike the test above, which calls our own handler directly.
    page._impl_obj.emit("crash", page)  # noqa: SLF001

    with pytest.raises(SurfaceUnavailableError):
        adapter.observe()

    context.close()
