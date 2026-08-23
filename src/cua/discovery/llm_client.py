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

from cua.surface.protocol import (
    Action,
    ClickAction,
    KeyPressAction,
    NavigateAction,
    ObservedElement,
    ReadAction,
    SelectAction,
    TargetDescriptor,
    TargetSignal,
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


DiscoveryTurn = ActionDecision | FinishDecision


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


def _serialize_inventory(elements: list[ObservedElement]) -> list[dict[str, object]]:
    return [
        {
            "ref": f"e{i}",
            "role": element.role,
            "accessible_name": element.accessible_name,
            "text": element.attributes.get("text", "")[:120],
            "value": element.attributes.get("value", ""),
            "frame_path": element.frame_path,
        }
        for i, element in enumerate(elements)
    ]


def _resolve_target(elements: list[ObservedElement], ref: str) -> TargetDescriptor:
    try:
        index = int(ref.removeprefix("e"))
        element = elements[index]
    except (ValueError, IndexError) as exc:
        raise ValueError(f"Model referenced unknown element_ref {ref!r}") from exc

    candidates: list[TargetSignal] = []
    dom_id = element.attributes.get("id", "")
    name_attr = element.attributes.get("name", "")
    text = element.attributes.get("text", "")

    if dom_id:
        candidates.append(TargetSignal(kind="dom_id", value=dom_id, robustness_rank=0))
    if element.accessible_name:
        candidates.append(
            TargetSignal(kind="accessible_name", value=element.accessible_name, robustness_rank=1)
        )
    if name_attr:
        candidates.append(
            TargetSignal(kind="css_fallback", value=f"[name='{name_attr}']", robustness_rank=2)
        )
    if text:
        candidates.append(
            TargetSignal(
                kind="role_and_text", value=f"{element.role}:{text[:60]}", robustness_rank=3
            )
        )
    if len(candidates) < 2:
        # Guaranteed fallback pair — always constructible from role alone, so every target
        # carries at least two independent (if weak) signals, per FR-008.
        candidates.append(
            TargetSignal(kind="role_and_text", value=f"{element.role}:", robustness_rank=4)
        )
        tag = element.attributes.get("tag", element.role)
        candidates.append(TargetSignal(kind="role_and_text", value=f"{tag}:", robustness_rank=5))

    label = element.accessible_name or f"{element.role} element ({ref})"
    return TargetDescriptor(label=label, signals=candidates, frame_path=element.frame_path)


def _current_value(elements: list[ObservedElement], ref: str) -> str:
    """The value/text currently shown at `ref`, for evidence/logging only (never what
    replay returns — replay always re-reads live via the resolved `TargetDescriptor`)."""
    try:
        index = int(ref.removeprefix("e"))
        element = elements[index]
    except (ValueError, IndexError):
        return ""
    return element.attributes.get("text") or element.attributes.get("value") or ""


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
        inventory = json.dumps(_serialize_inventory(elements), indent=2)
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
                output_sources[output_name] = _resolve_target(elements, element_ref)
                observed_values[output_name] = _current_value(elements, element_ref)
            summary = str(args.get("summary", ""))
            return FinishDecision(
                output_sources=output_sources, observed_values=observed_values, summary=summary
            )

        action = _build_action(call.name or "", args, elements)
        return ActionDecision(
            action=action, reasoning=reasoning, expected_postcondition=expected_postcondition
        )


def _build_action(name: str, args: dict[str, object], elements: list[ObservedElement]) -> Action:
    if name == "click":
        return ClickAction(target=_resolve_target(elements, str(args["element_ref"])))
    if name == "type":
        return TypeAction(
            target=_resolve_target(elements, str(args["element_ref"])), value=str(args["value"])
        )
    if name == "select":
        return SelectAction(
            target=_resolve_target(elements, str(args["element_ref"])), value=str(args["value"])
        )
    if name == "navigate":
        return NavigateAction(url=str(args["url"]))
    if name == "key_press":
        ref = args.get("element_ref")
        target = _resolve_target(elements, str(ref)) if ref else None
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
        return ReadAction(target=_resolve_target(elements, str(args["element_ref"])))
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
    "DEFAULT_MODEL",
    "CHEAP_MODEL",
]
