"""A documented, unimplemented seam for a native desktop surface (Constitution III).

This class exists to prove the `SurfaceAdapter` Protocol holds across surface families, not
just across web-rendering engines: it satisfies the same structural interface as
`PlaywrightAdapter` (see `playwright_adapter.py`), so `discovery/` and `replay/` code never
has to change to target it. It is deliberately not built out — native desktop support is
explicitly designed-for-not-built per the project brief's anti-goals and Constitution
Principle IX — but it is a real, typed class raising a specific, documented error, never a
bare `pass` or a `TODO`.

A production implementation would drive a native desktop application through the host
platform's accessibility API (e.g. macOS `AXUIElement` / the Accessibility API, Windows UI
Automation, or AT-SPI on Linux): `observe()` would walk that platform's accessibility tree
to build the same `Observation`/`ObservedElement` shape `PlaywrightAdapter` produces (role,
accessible name, bounds, and a synthetic `frame_path` standing in for window/pane nesting),
and `act()` would dispatch the same seven `Action` variants through platform-native input
synthesis (e.g. `AXUIElementPerformAction`, `SendInput`) instead of Playwright calls. Because
both adapters implement the identical `SurfaceAdapter` Protocol, a recorded capability
artifact's steps, checkpoints, and target signals would not need to change shape to target a
desktop surface — only the adapter swaps.
"""

from __future__ import annotations

from cua.surface.protocol import Action, ActionResult, Observation


class DesktopAdapter:
    """Unimplemented `SurfaceAdapter` for native desktop applications.

    Every method raises `NotImplementedError` describing exactly what a real implementation
    would need to do, so this class documents the seam rather than merely gesturing at it.
    """

    def observe(self) -> Observation:
        raise NotImplementedError(
            "DesktopAdapter.observe() is an intentionally unimplemented seam. A production "
            "implementation would walk the host platform's accessibility tree (macOS "
            "Accessibility API / AXUIElement, Windows UI Automation, or AT-SPI on Linux) and "
            "build an Observation with the same ObservedElement shape PlaywrightAdapter "
            "produces (role, accessible_name, bounds, frame_path standing in for "
            "window/pane nesting). Not built: desktop support is designed-for, not built, "
            "per the project's anti-goals."
        )

    def act(self, action: Action) -> ActionResult:
        raise NotImplementedError(
            "DesktopAdapter.act() is an intentionally unimplemented seam. A production "
            "implementation would dispatch the same seven Action variants "
            "(click/type/select/navigate/key_press/wait/read) through platform-native input "
            "synthesis (e.g. AXUIElementPerformAction, SendInput) instead of Playwright "
            "calls, so a recorded capability artifact would not need to change shape to "
            f"target a desktop surface. Received: {action.kind!r}. Not built: desktop "
            "support is designed-for, not built, per the project's anti-goals."
        )
