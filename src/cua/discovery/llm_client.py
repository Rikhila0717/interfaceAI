"""The thin `google-genai` SDK client — the ONLY module permitted to import `google.genai`
(Constitution Principle II; enforced by `tests/boundary/test_determinism_boundary.py`).

Gemini function declarations use an OpenAPI-schema subset with limited support for
`anyOf`/discriminated-union parameter types, so a single function whose parameter is the
full `Action` union does not map cleanly onto it (see `research.md`). This client exposes
one function per `Action` kind, each with a flat, non-union parameter schema — actions refer
to on-screen elements by a short `element_ref` string from the numbered inventory sent in the
prompt, not by a full `TargetDescriptor`. This module reconstructs the real, ranked,
multi-signal `TargetDescriptor` server-side from the `ObservedElement` the model pointed at,
so robustness (FR-008) never depends on the model supplying independent signals itself."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict

from cua.discovery.target_resolution import current_value, resolve_target, serialize_inventory
from cua.evidence.redact import redact_inventory
from cua.surface.protocol import (
    Action,
    ClickAction,
    KeyPressAction,
    NavigateAction,
    ObservedElement,
    ReadAction,
    SelectAction,
    TargetDescriptor,
    TypeAction,
    WaitAction,
    WaitCondition,
)

DEFAULT_MODEL = "gemini-flash-latest"
CHEAP_MODEL = "gemini-flash-lite-latest"
# Pinned to Google's own auto-updating "-latest" aliases rather than a dated snapshot
# (e.g. "gemini-2.5-pro"), which was the original default here and returned a hard 404
# "no longer available to new users" during the real discovery run this system requires
# (research.md flagged this exact risk — verify current model IDs before the first run).
# "-latest" is also what worked on a free-tier key with zero pro-tier quota: the "pro"
# family (gemini-3.1-pro, behind gemini-pro-latest) 429'd on request #1 with a $0 free-tier
# limit, while gemini-flash-latest succeeded immediately. `--model` on `cua discover` still
# overrides this for anyone with pro-tier access.

_FINISH_FUNCTION = "finish_goal"
_WAIT_KINDS = ("fixed_delay", "element_present", "element_absent", "url_matches")


class ActionDecision(BaseModel):
    """One turn's decision: an action to take plus the model's stated reasoning."""

    model_config = ConfigDict(frozen=True)

    action: Action
    reasoning: str
    expected_postcondition: str
    provider: str = "gemini"
    """Which `DiscoveryLLM` implementation produced this decision — beyond-assignment-scope
    LLM-provider-fallback addition (see research.md), copied onto `DiscoveryDecision` by
    `discovery/loop.py` (data-model.md). Defaults to `"gemini"` so every pre-existing call
    site building an `ActionDecision` directly (tests, fixtures) keeps working unchanged."""
    model: str = DEFAULT_MODEL


class FinishDecision(BaseModel):
    """The model's declaration that the goal has been achieved (spec FR-002).

    `output_sources` — not raw values — is what makes the eventual artifact replayable:
    each output is where on screen to find it (a real `TargetDescriptor`, resolved from the
    `element_ref` the model pointed at), so replay can re-read the *live* value rather than
    only ever returning the value captured at discovery time (spec R3.4). `observed_values`
    is the value seen at each of those locations at discovery time — evidence/logging only,
    never what replay returns.
    """

    model_config = ConfigDict(frozen=True)

    output_sources: dict[str, TargetDescriptor]
    observed_values: dict[str, str]
    summary: str
    provider: str = "gemini"
    model: str = DEFAULT_MODEL


DiscoveryTurn = ActionDecision | FinishDecision


class LLMUnavailableError(Exception):
    """Raised by a `DiscoveryLLM.decide()` implementation when the provider itself is
    unreachable — every retry exhausted, not an ordinary decision-parsing bug in our own
    code. Analogous to `SurfaceUnavailableError` (`surface/protocol.py`) for the LLM side of
    the seam. Found live: `GroqLLMClient` exhausting its retries against a rate-limited
    account used to let a raw `groq.RateLimitError` propagate uncaught, crashing the whole
    process instead of a clean, typed stop (see research.md "LLM provider fallback"). Never
    raised by `LLMClient` (Gemini) — `FallbackLLMClient` needs the *raw*
    `google.genai.errors.ServerError`/`ClientError` from the primary to decide whether to
    fall back at all; translating them here first would break that detection. This means a
    bare Gemini-only run (no `GROQ_API_KEY` configured) exhausting Gemini's own retries is a
    known, separate, not-yet-covered gap — see `/REPORT.md` Cuts."""


class DiscoveryLLM(Protocol):
    """The one interface `discovery/loop.py` depends on for decisions — mirrors the
    `SurfaceAdapter`/`ArtifactStore` Protocol pattern used elsewhere in this codebase, so the
    control-flow logic in `run_discovery()` (dead-end detection, stop reasons, confirmation
    gating) is unit-testable with a fake, no network or model access required. `LLMClient`
    satisfies this structurally, with no changes needed."""

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn: ...


def _function_declarations() -> list[types.FunctionDeclaration]:
    ref_prop = {
        "element_ref": {
            "type": "string",
            "description": "The `ref` of the target element from the current inventory.",
        }
    }
    return [
        types.FunctionDeclaration(
            name="click",
            description="Click a button, link, or other clickable element.",
            parameters_json_schema={
                "type": "object",
                "properties": ref_prop,
                "required": ["element_ref"],
            },
        ),
        types.FunctionDeclaration(
            name="type",
            description="Type text into a field, replacing its current content.",
            parameters_json_schema={
                "type": "object",
                "properties": {**ref_prop, "value": {"type": "string"}},
                "required": ["element_ref", "value"],
            },
        ),
        types.FunctionDeclaration(
            name="select",
            description="Choose an option in a dropdown/select control.",
            parameters_json_schema={
                "type": "object",
                "properties": {**ref_prop, "value": {"type": "string"}},
                "required": ["element_ref", "value"],
            },
        ),
        types.FunctionDeclaration(
            name="navigate",
            description="Go directly to a URL.",
            parameters_json_schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        ),
        types.FunctionDeclaration(
            name="key_press",
            description="Send a single key, optionally focused on a specific element first.",
            parameters_json_schema={
                "type": "object",
                "properties": {"value": {"type": "string"}, "element_ref": {"type": "string"}},
                "required": ["value"],
            },
        ),
        types.FunctionDeclaration(
            name="wait",
            description="Wait for a condition before the next observation.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["fixed_delay", "element_present", "element_absent", "url_matches"],
                    },
                    "value": {"type": "string"},
                    "timeout_seconds": {"type": "number"},
                },
                "required": ["kind"],
            },
        ),
        types.FunctionDeclaration(
            name="read",
            description="Note an element's content as relevant to the goal, without acting on it.",
            parameters_json_schema={
                "type": "object",
                "properties": ref_prop,
                "required": ["element_ref"],
            },
        ),
        types.FunctionDeclaration(
            name=_FINISH_FUNCTION,
            description="Declare that the goal has been fully achieved.",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "outputs": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                        "description": (
                            "Maps each output name the goal asked for to the `ref` of the "
                            "element on screen that shows it (e.g. "
                            '{"savings_balance": "e5"}) — NOT the value itself. Pass an '
                            "empty object if the goal has no output to report."
                        ),
                    },
                    "summary": {"type": "string"},
                },
                "required": ["outputs", "summary"],
            },
        ),
    ]


class LLMClient:
    """Wraps the `google-genai` SDK behind one narrow interface (research.md: LLM layer
    decision) — swappable at this single point."""

    def __init__(
        self, *, api_key: str, model: str = DEFAULT_MODEL, system_prompt: str | None = None
    ) -> None:
        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._tools: types.ToolListUnion = [
            types.Tool(function_declarations=_function_declarations())
        ]
        self._system_prompt = system_prompt or _load_default_prompt()

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        # Redact the model-bound copy only (spec FR-029, EXT-2, research.md §3) — `elements`
        # itself stays unredacted below for `resolve_target()`/`current_value()`.
        redacted_inventory, _ = redact_inventory(serialize_inventory(elements))
        inventory = json.dumps(redacted_inventory, indent=2)
        prompt_text = (
            f"Goal: {goal}\n\n"
            f"History so far:\n{history_summary or '(nothing yet — this is the first step)'}\n\n"
            f"Current element inventory (JSON):\n{inventory}\n"
        )
        parts: list[types.Part] = [types.Part.from_text(text=prompt_text)]
        if screenshot_bytes:
            parts.append(types.Part.from_bytes(data=screenshot_bytes, mime_type="image/png"))

        response = self._client.models.generate_content(
            model=self._model,
            contents=types.Content(role="user", parts=parts),
            config=types.GenerateContentConfig(
                system_instruction=self._system_prompt, tools=self._tools
            ),
        )
        return self._parse_response(response, elements)

    def _parse_response(
        self, response: types.GenerateContentResponse, elements: list[ObservedElement]
    ) -> DiscoveryTurn:
        calls = response.function_calls
        if not calls:
            raise ValueError("Model did not call any function; cannot derive a decision.")
        call = calls[0]
        args = dict(call.args or {})
        reasoning, expected_postcondition = _extract_reasoning(response)

        if call.name == _FINISH_FUNCTION:
            raw_outputs = {str(k): str(v) for k, v in dict(args.get("outputs") or {}).items()}
            output_sources: dict[str, TargetDescriptor] = {}
            observed_values: dict[str, str] = {}
            for output_name, element_ref in raw_outputs.items():
                output_sources[output_name] = resolve_target(elements, element_ref)
                observed_values[output_name] = current_value(elements, element_ref)
            summary = str(args.get("summary", ""))
            return FinishDecision(
                output_sources=output_sources,
                observed_values=observed_values,
                summary=summary,
                provider="gemini",
                model=self._model,
            )

        action = _build_action(call.name or "", args, elements)
        return ActionDecision(
            action=action,
            reasoning=reasoning,
            expected_postcondition=expected_postcondition,
            provider="gemini",
            model=self._model,
        )


def _build_action(name: str, args: dict[str, object], elements: list[ObservedElement]) -> Action:
    if name == "click":
        return ClickAction(target=resolve_target(elements, str(args["element_ref"])))
    if name == "type":
        return TypeAction(
            target=resolve_target(elements, str(args["element_ref"])), value=str(args["value"])
        )
    if name == "select":
        return SelectAction(
            target=resolve_target(elements, str(args["element_ref"])), value=str(args["value"])
        )
    if name == "navigate":
        return NavigateAction(url=str(args["url"]))
    if name == "key_press":
        ref = args.get("element_ref")
        target = resolve_target(elements, str(ref)) if ref else None
        return KeyPressAction(target=target, value=str(args["value"]))
    if name == "wait":
        raw_kind = str(args.get("kind", "fixed_delay"))
        kind = raw_kind if raw_kind in _WAIT_KINDS else "fixed_delay"
        raw_value = args.get("value")
        return WaitAction(
            wait_for=WaitCondition(
                kind=kind,  # type: ignore[arg-type]
                value=str(raw_value) if raw_value is not None else None,
                timeout_seconds=float(str(args.get("timeout_seconds", 10.0))),
            )
        )
    if name == "read":
        return ReadAction(target=resolve_target(elements, str(args["element_ref"])))
    raise ValueError(f"Model called unknown function {name!r}")


def _extract_reasoning(response: types.GenerateContentResponse) -> tuple[str, str]:
    text = (response.text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        payload = json.loads(text)
        return str(payload.get("reasoning", "")), str(payload.get("expected_postcondition", ""))
    except (ValueError, TypeError, AttributeError):
        return text, ""


def _load_default_prompt() -> str:
    prompt_path = Path(__file__).resolve().parent / "prompts" / "discovery_v1.md"
    return prompt_path.read_text(encoding="utf-8")


__all__ = [
    "ActionDecision",
    "FinishDecision",
    "DiscoveryLLM",
    "DiscoveryTurn",
    "LLMClient",
    "LLMUnavailableError",
    "DEFAULT_MODEL",
    "CHEAP_MODEL",
]
