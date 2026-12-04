"""The one implemented `SurfaceAdapter`: Chromium via Playwright, headed, accessibility-tree
first (spec R1.4, R1.5). Uses Playwright's **sync** API deliberately — this is a
single-session, single-operator tool (no concurrent automation runs sharing a process), so
sync Playwright keeps `discovery/`, `replay/`, and the CLI free of asyncio plumbing that
nothing here actually needs (Constitution Principle IX: no abstraction beyond what a
requirement demands). No Playwright type — `Page`, `Locator`, `Frame` — ever leaves this
module; every public method takes and returns only the types defined in `surface/protocol.py`.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from playwright.sync_api import Frame, Locator, Page

from cua.control.lease import LeaseStore, require_holder
from cua.surface.protocol import (
    Action,
    ActionResult,
    BoundingBox,
    ClickAction,
    KeyPressAction,
    NavigateAction,
    Observation,
    ObservedElement,
    ReadAction,
    SelectAction,
    SurfaceUnavailableError,
    TargetDescriptor,
    TargetSignal,
    TypeAction,
    WaitAction,
)

# Accessibility roles worth cataloguing in every Observation. Deliberately covers the
# interactive/structural roles a legacy back-office form-and-table UI actually uses;
# Playwright's role engine infers these from tag semantics even on markup with no
# data-testid or explicit ARIA attributes (FR-044), which is what makes this
# accessibility-first rather than markup-dependent.
_OBSERVED_ROLES: tuple[str, ...] = (
    "button",
    "link",
    "textbox",
    "searchbox",
    "checkbox",
    "radio",
    "combobox",
    "heading",
    "table",
    "row",
    "cell",
    "columnheader",
    "form",
    "listitem",
    "alert",
    "dialog",
)


class PlaywrightAdapter:
    """A `SurfaceAdapter` implementation over one Playwright `Page`."""

    def __init__(
        self,
        page: Page,
        *,
        run_id: str,
        screenshot_dir: Path | None = None,
        lease_store: LeaseStore | None = None,
    ) -> None:
        self._page = page
        self._run_id = run_id
        self._screenshot_dir = screenshot_dir
        self._step_index = 0
        # `lease_store`, if given, makes `act()` the enforcement point spec data-model.md
        # names explicitly: "the surface adapter's action methods check `ControlLease.holder`
        # and refuse to act if it is not 'agent'" (FR-037). `None` (the default) means no
        # escalation machinery is in play for this adapter instance — every action is
        # implicitly agent-held, matching every call site before User Story 4 existed.
        self._lease_store = lease_store
        # A crashed renderer (e.g. OOM-killed by the OS) leaves `Page.is_closed()` False —
        # the page object is still there, it just can't render anything — so `is_closed()`
        # alone can't detect it. Found live (manual final-validation pass): a replay's
        # `observe()` immediately after a successful navigate returned `url="about:blank"`,
        # zero elements, no exception anywhere — `_extract_elements()`'s per-role
        # `except Exception: continue` was silently swallowing the "ongoing and subsequent
        # operations will throw" error Playwright's own docs promise on a crashed page,
        # producing a garbage empty `Observation` instead of a detected surface failure.
        # Listening for the `crash` event, which Playwright fires exactly on this condition,
        # is the one way to actually see it happen.
        self._crashed = False
        page.on("crash", self._on_crash)

    def _on_crash(self, _page: Page) -> None:
        self._crashed = True

    # -- perception ---------------------------------------------------------------

    def observe(self) -> Observation:
        """Build an Observation from the accessibility tree of every frame on the page,
        plus a screenshot as supporting context (FR-004: never the primary signal). Raises
        `SurfaceUnavailableError` if the page itself has been closed — found live after a
        `dead_end` intervention sat unresolved long enough for the headed browser to become
        unreachable; letting Playwright's own `TargetClosedError` propagate here used to
        crash the whole process instead of giving the caller something typed to react to —
        or if the page's renderer has crashed (see `__init__`'s `_crashed` flag)."""
        if self._page.is_closed():
            raise SurfaceUnavailableError(
                f"Page for run {self._run_id!r} is closed — the browser is no longer "
                "reachable (e.g. closed while a human-escalation wait was pending)."
            )
        if self._crashed:
            raise SurfaceUnavailableError(
                f"Page for run {self._run_id!r} has crashed — its renderer is gone (e.g. "
                "OOM-killed by the OS); the page object itself is still open but nothing "
                "on it can be observed or acted on."
            )
        step_index = self._step_index
        self._step_index += 1

        elements: list[ObservedElement] = []
        for frame in self._page.frames:
            frame_path = self._frame_path(frame)
            elements.extend(self._extract_elements(frame, frame_path))

        screenshot_ref = self._capture_screenshot(step_index)
        state_hash = self._compute_state_hash(elements)

        return Observation(
            run_id=self._run_id,
            step_index=step_index,
            url=self._page.url,
            elements=elements,
            screenshot_ref=screenshot_ref,
            state_hash=state_hash,
            captured_at=datetime.now(UTC),
        )

    def _frame_path(self, frame: Frame) -> list[str]:
        path: list[str] = []
        current: Frame | None = frame
        while current is not None and current.parent_frame is not None:
            path.append(current.name or current.url)
            current = current.parent_frame
        path.reverse()
        return path

    def _extract_elements(self, frame: Frame, frame_path: list[str]) -> list[ObservedElement]:
        elements: list[ObservedElement] = []
        for role in _OBSERVED_ROLES:
            locator = frame.get_by_role(role)  # type: ignore[arg-type]
            try:
                count = locator.count()
            except Exception:  # frame navigated away mid-enumeration, etc.
                continue
            for i in range(count):
                item = locator.nth(i)
                try:
                    box = item.bounding_box(timeout=500)
                except Exception:
                    box = None
                if box is None:
                    continue
                try:
                    # Only genuine accessible-name sources: explicit ARIA label, visible
                    # text, or — per standard HTML accessible-name computation — the
                    # `value` attribute of a button-type `<input>` (which has no
                    # `innerText` of its own; its rendered label IS its `value`). NOT the
                    # `name`/`id` DOM attributes — those are exposed separately via
                    # `attributes` below and resolved as `dom_id`/`css_fallback` signals.
                    # Conflating an attribute value into `accessible_name` would produce a
                    # signal that claims to be a semantic label but can never actually be
                    # resolved by `get_by_text()` (the resolution strategy for that signal
                    # kind), since a `name`/`id` attribute value isn't rendered text.
                    name = item.evaluate(
                        "e => e.getAttribute('aria-label') || e.innerText || "
                        "(['button','submit','reset'].includes("
                        "(e.getAttribute('type')||'').toLowerCase()) ? e.value : null) || null"
                    )
                except Exception:
                    name = None
                try:
                    attrs = item.evaluate(
                        "e => ({id: e.id || '', name: e.getAttribute('name') || '', "
                        "text: (e.innerText || '').slice(0, 200), tag: e.tagName.toLowerCase(), "
                        "value: (e.value !== undefined ? String(e.value) : '')})"
                    )
                except Exception:
                    attrs = {}
                elements.append(
                    ObservedElement(
                        frame_path=frame_path,
                        role=role,
                        accessible_name=name,
                        bounds=BoundingBox(
                            x=box["x"], y=box["y"], width=box["width"], height=box["height"]
                        ),
                        attributes={str(k): str(v) for k, v in attrs.items()} if attrs else {},
                    )
                )
        return elements

    def _capture_screenshot(self, step_index: int) -> str:
        if self._screenshot_dir is None:
            return ""
        self._screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self._screenshot_dir / f"step_{step_index:04d}.png"
        self._page.screenshot(path=str(path))
        return str(path)

    @staticmethod
    def _compute_state_hash(elements: list[ObservedElement]) -> str:
        # Includes each element's current `value`/`text`, not just its identity
        # (frame_path/role/accessible_name) — a `type` or `select` action that changes a
        # field's content but not the set of elements on screen must still register as
        # progress, or the dead-end detector would treat every successful form-fill as no
        # progress at all (spec FR-003 / Clarification: "no observable screen-state change").
        parts = sorted(
            f"{'/'.join(e.frame_path)}|{e.role}|{e.accessible_name or ''}|"
            f"{e.attributes.get('value', '')}|{e.attributes.get('text', '')}"
            for e in elements
        )
        digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
        return digest

    # -- actuation ------------------------------------------------------------------

    def act(self, action: Action) -> ActionResult:
        # Checked before the try block below on purpose: a control-transfer violation is a
        # programming/orchestration error, not a normal action failure — it must propagate
        # as `ControlError`, never get silently folded into `ActionResult.succeeded=False`
        # the way a failed click does (Constitution: failures classified, not conflated).
        if self._lease_store is not None:
            require_holder(self._lease_store.read_lease(self._run_id), actor="agent")

        error: str | None = None
        succeeded = False
        resolved_signal: TargetSignal | None = None
        is_drift = False

        try:
            if isinstance(action, NavigateAction):
                self._page.goto(action.url)
                succeeded = True
            elif isinstance(action, WaitAction):
                self._perform_wait(action)
                succeeded = True
            elif isinstance(action, KeyPressAction) and action.target is None:
                self._page.keyboard.press(action.value)
                succeeded = True
            else:
                target = action.target
                if target is None:
                    raise ValueError(f"{action.kind} action requires a target")
                locator, resolved_signal = self._resolve(target)
                is_drift = resolved_signal.robustness_rank != min(
                    s.robustness_rank for s in target.signals
                )
                self._perform_on_locator(action, locator)
                succeeded = True
        except Exception as exc:  # noqa: BLE001 - reported in ActionResult, not swallowed
            error = str(exc)
            succeeded = False

        return ActionResult(
            action=action,
            resolved_signal=resolved_signal,
            is_drift=is_drift,
            succeeded=succeeded,
            post_observation=self.observe(),
            error=error,
        )

    def _perform_wait(self, action: WaitAction) -> None:
        condition = action.wait_for
        timeout_ms = condition.timeout_seconds * 1000
        if condition.kind == "fixed_delay":
            self._page.wait_for_timeout(timeout_ms)
        elif condition.kind == "url_matches" and isinstance(condition.value, str):
            self._page.wait_for_url(condition.value, timeout=timeout_ms)
        elif condition.kind in {"element_present", "element_absent"} and isinstance(
            condition.value, str
        ):
            if condition.kind == "element_present":
                self._page.locator(condition.value).wait_for(state="visible", timeout=timeout_ms)
            else:
                self._page.locator(condition.value).wait_for(state="hidden", timeout=timeout_ms)
        else:
            self._page.wait_for_timeout(timeout_ms)

    def _perform_on_locator(
        self,
        action: ClickAction | TypeAction | SelectAction | KeyPressAction | ReadAction,
        locator: Locator,
    ) -> None:
        if isinstance(action, ClickAction):
            locator.click()
        elif isinstance(action, TypeAction):
            locator.fill(action.value)
        elif isinstance(action, SelectAction):
            locator.select_option(action.value)
        elif isinstance(action, KeyPressAction):
            locator.press(action.value)
        elif isinstance(action, ReadAction):
            locator.wait_for(state="visible", timeout=2000)

    def _resolve(self, target: TargetDescriptor) -> tuple[Locator, TargetSignal]:
        """Try each signal in robustness order; the first unambiguous (`count() == 1`)
        match wins. A signal kind this adapter cannot resolve (currently
        `frame_relative_position` — deliberately not implemented, see module docstring's
        scope note) is skipped, falling through to the next-ranked signal."""
        frame = self._frame_for_path(target.frame_path)
        for signal in sorted(target.signals, key=lambda s: s.robustness_rank):
            locator = self._locator_for_signal(frame, signal)
            if locator is None:
                continue
            try:
                if locator.count() == 1:
                    return locator, signal
            except Exception:
                continue
        raise LookupError(f"No unambiguous match for target {target.label!r}")

    def _frame_for_path(self, frame_path: list[str]) -> Page | Frame:
        if not frame_path:
            return self._page
        target_name = frame_path[-1]
        for frame in self._page.frames:
            if frame.name == target_name:
                return frame
        return self._page

    def _locator_for_signal(self, context: Page | Frame, signal: TargetSignal) -> Locator | None:
        if signal.kind == "dom_id":
            return context.locator(f"#{signal.value}")
        if signal.kind == "css_fallback":
            return context.locator(signal.value)
        if signal.kind == "accessible_name":
            return context.get_by_text(signal.value, exact=True)
        if signal.kind == "role_and_text":
            role, _, text = signal.value.partition(":")
            return context.get_by_role(role, name=text)  # type: ignore[arg-type]
        return None  # frame_relative_position: not implemented (see docstring)
