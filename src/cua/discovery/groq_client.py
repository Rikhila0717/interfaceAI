"""The Groq SDK client — a fallback `DiscoveryLLM` implementation, beyond-assignment-scope
(maps to no requirement ID; see research.md "LLM provider fallback"). This is the second
module (alongside `google.genai` in `llm_client.py`) permitted to import an LLM provider SDK
under Constitution Principle II v1.2.0.

Unlike Gemini's function-calling, which has limited `anyOf`/discriminated-union support and
forces one flat function per `Action` kind (see `llm_client.py`), Groq's OpenAI-compatible
tool-calling supports full JSON Schema natively. This client exposes a single `perform_action`
tool whose parameters schema is a real `oneOf` over the `Action` discriminated union (plus an
eighth `finish` branch for goal completion). Actions still refer to on-screen elements by a
short `element_ref` string, never a full `TargetDescriptor` — `target_resolution.py`
reconstructs the real, ranked, multi-signal descriptor server-side, exactly as `llm_client.py`
does, so robustness (FR-008) never depends on the model supplying independent signals itself.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import groq
from groq import Groq
from groq.types.chat import (
    ChatCompletion,
    ChatCompletionAssistantMessageParam,
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionToolParam,
    ChatCompletionUserMessageParam,
)

from cua.discovery.llm_client import (
    ActionDecision,
    DiscoveryTurn,
    FinishDecision,
    LLMUnavailableError,
)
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

DEFAULT_MODEL = "openai/gpt-oss-120b"
# Re-pinned 2026-08-23 after a genuine live fallback test: `meta-llama/llama-4-scout-17b-16e-
# instruct` (the original, vision-capable pick) no longer exists in Groq's model catalog at
# all — a real 404 from the live API, not a hypothetical. Confirmed via a second live probe
# that NO currently-available Groq model accepts an `image_url` content part (`gpt-oss-120b`
# hard-400s with "content must be a string" rather than silently ignoring it) — the exact
# risk this module's original vision-first pick was chosen to avoid, now unavoidable because
# the model that avoided it is gone. `decide()` below sends text-only content unconditionally
# as a result; see research.md "LLM provider fallback" for the full dated account.

_TOOL_NAME = "perform_action"
_WAIT_KINDS = ("fixed_delay", "element_present", "element_absent", "url_matches")


def _action_schema() -> dict[str, Any]:
    """A real `oneOf`-based JSON Schema over the `Action` discriminated union (plus a
    `finish` branch), unlike Gemini's one-function-per-kind workaround — Groq/OpenAI's
    tool-calling has no equivalent schema-expressiveness limitation to work around."""
    ref_prop = {
        "element_ref": {
            "type": "string",
            "description": "The `ref` of the target element from the current inventory.",
        }
    }
    reasoning_props = {
        "reasoning": {"type": "string", "description": "Why you chose this action."},
        "expected_postcondition": {
            "type": "string",
            "description": "What you expect to be true on screen right after this succeeds.",
        },
    }
    return {
        "type": "object",
        "oneOf": [
            {
                "properties": {
                    "kind": {"const": "click"},
                    **ref_prop,
                    **reasoning_props,
                },
                "required": ["kind", "element_ref", "reasoning", "expected_postcondition"],
            },
            {
                "properties": {
                    "kind": {"const": "type"},
                    **ref_prop,
                    "value": {"type": "string"},
                    **reasoning_props,
                },
                "required": [
                    "kind",
                    "element_ref",
                    "value",
                    "reasoning",
                    "expected_postcondition",
                ],
            },
            {
                "properties": {
                    "kind": {"const": "select"},
                    **ref_prop,
                    "value": {"type": "string"},
                    **reasoning_props,
                },
                "required": [
                    "kind",
                    "element_ref",
                    "value",
                    "reasoning",
                    "expected_postcondition",
                ],
            },
            {
                "properties": {
                    "kind": {"const": "navigate"},
                    "url": {"type": "string"},
                    **reasoning_props,
                },
                "required": ["kind", "url", "reasoning", "expected_postcondition"],
            },
            {
                "properties": {
                    "kind": {"const": "key_press"},
                    "value": {"type": "string"},
                    "element_ref": ref_prop["element_ref"],
                    **reasoning_props,
                },
                "required": ["kind", "value", "reasoning", "expected_postcondition"],
            },
            {
                "properties": {
                    "kind": {"const": "wait"},
                    "wait_kind": {"type": "string", "enum": list(_WAIT_KINDS)},
                    "value": {"type": "string"},
                    "timeout_seconds": {"type": "number"},
                    **reasoning_props,
                },
                "required": ["kind", "wait_kind", "reasoning", "expected_postcondition"],
            },
            {
                "properties": {
                    "kind": {"const": "read"},
                    **ref_prop,
                    **reasoning_props,
                },
                "required": ["kind", "element_ref", "reasoning", "expected_postcondition"],
            },
            {
                "properties": {
                    "kind": {"const": "finish"},
                    "outputs": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                        "description": (
                            "Maps each output name the goal asked for to the `ref` of the "
                            "element on screen that shows it — NOT the value itself. Pass an "
                            "empty object if the goal has no output to report."
                        ),
                    },
                    "summary": {"type": "string"},
                },
                "required": ["kind", "outputs", "summary"],
            },
        ],
    }


def _tools() -> list[ChatCompletionToolParam]:
    return [
        ChatCompletionToolParam(
            type="function",
            function={
                "name": _TOOL_NAME,
                "description": "Take exactly one action against the current screen.",
                "parameters": _action_schema(),
            },
        )
    ]


def _build_action(args: dict[str, Any], elements: list[ObservedElement]) -> Action:
    kind = args["kind"]
    if kind == "click":
        return ClickAction(target=resolve_target(elements, str(args["element_ref"])))
    if kind == "type":
        return TypeAction(
            target=resolve_target(elements, str(args["element_ref"])), value=str(args["value"])
        )
    if kind == "select":
        return SelectAction(
            target=resolve_target(elements, str(args["element_ref"])), value=str(args["value"])
        )
    if kind == "navigate":
        return NavigateAction(url=str(args["url"]))
    if kind == "key_press":
        ref = args.get("element_ref")
        target = resolve_target(elements, str(ref)) if ref else None
        return KeyPressAction(target=target, value=str(args["value"]))
    if kind == "wait":
        raw_kind = str(args.get("wait_kind", "fixed_delay"))
        wait_kind = raw_kind if raw_kind in _WAIT_KINDS else "fixed_delay"
        raw_value = args.get("value")
        return WaitAction(
            wait_for=WaitCondition(
                kind=wait_kind,  # type: ignore[arg-type]
                value=str(raw_value) if raw_value is not None else None,
                timeout_seconds=float(str(args.get("timeout_seconds", 10.0))),
            )
        )
    if kind == "read":
        return ReadAction(target=resolve_target(elements, str(args["element_ref"])))
    raise ValueError(f"Model called perform_action with unknown kind {kind!r}")


class GroqLLMClient:
    """Satisfies the `DiscoveryLLM` Protocol (`llm_client.py`) structurally — no shared base
    class needed, matching how `LLMClient` already does this."""

    def __init__(
        self, *, api_key: str, model: str = DEFAULT_MODEL, system_prompt: str | None = None
    ) -> None:
        self._client = Groq(api_key=api_key, max_retries=5)
        # Default is 2. Bumped to 5 after a live run exhausted the default's 3 total
        # attempts against a rate-limited free-tier account and crashed uncaught (fixed
        # separately by `LLMUnavailableError` below) — more attempts gives a transient
        # per-minute budget more chances to free up mid-backoff. This does not reduce how
        # many tokens a call costs; it is a complement to the request-size trims below, not
        # a substitute. See research.md "LLM provider fallback".
        self._model = model
        self._tools = _tools()
        self._system_prompt = system_prompt or _load_default_prompt()

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        del screenshot_bytes
        # No currently-available Groq model accepts an `image_url` content part — verified
        # live 2026-08-23: `openai/gpt-oss-120b` hard-400s ("content must be a string") rather
        # than silently ignoring it, and the vision-capable model this client originally
        # targeted (`meta-llama/llama-4-scout-17b-16e-instruct`) no longer exists in Groq's
        # catalog at all. Content is plain text unconditionally; the screenshot is always
        # dropped on this path. This degrades supporting context (FR-004) but not the primary
        # signal — the accessibility-tree element inventory below is unaffected and remains
        # authoritative, exactly as it is for the Gemini path. See research.md "LLM provider
        # fallback" for the full dated account.
        # Redact the model-bound copy only (spec FR-029, EXT-2, research.md §3) — `elements`
        # itself stays unredacted below for `resolve_target()`/`current_value()`.
        redacted_inventory, _ = redact_inventory(serialize_inventory(elements))
        inventory = json.dumps(redacted_inventory, indent=2)

        # Restructured into real multi-turn messages (2026-08-24), not one flattened
        # string, so Groq's automatic prefix-based prompt caching (gpt-oss models; cached
        # tokens don't count against rate limits — verified against Groq's docs) can
        # actually apply: the system prompt and this "Goal: ..." message stay byte-
        # identical for the whole run and cache reliably from the second call onward. Only
        # the final inventory message is genuinely new every call, as it must be — it's the
        # current screen state, never cacheable by construction. The history portion
        # (already bounded by loop.py's `HISTORY_WINDOW`) grows as a stable, cache-eligible
        # prefix while short, then loses that stability once the window starts sliding —
        # an accepted tradeoff between bounded prompt size and cache stability, not an
        # oversight; see research.md "LLM provider fallback" for the full account.
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(role="system", content=self._system_prompt),
            ChatCompletionUserMessageParam(role="user", content=f"Goal: {goal}"),
        ]
        if history_summary:
            for line in history_summary.split("\n"):
                messages.append(ChatCompletionAssistantMessageParam(role="assistant", content=line))
        else:
            messages.append(
                ChatCompletionUserMessageParam(
                    role="user", content="(nothing yet — this is the first step)"
                )
            )
        messages.append(
            ChatCompletionUserMessageParam(
                role="user", content=f"Current element inventory (JSON):\n{inventory}"
            )
        )

        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                tools=self._tools,
                tool_choice="required",
            )
        except groq.APIError as exc:
            # Covers RateLimitError/InternalServerError/APIConnectionError/APITimeoutError
            # alike — every retry (max_retries=5 above) already exhausted. Found live: this
            # used to propagate raw and crash the whole process. Never a bare
            # `except Exception` — a bug in our own response parsing below still surfaces
            # as itself, not masked as "provider unavailable".
            raise LLMUnavailableError(f"Groq API unavailable after retries: {exc}") from exc
        return self._parse_response(response, elements)

    def _parse_response(
        self, response: ChatCompletion, elements: list[ObservedElement]
    ) -> DiscoveryTurn:
        message = response.choices[0].message
        calls = message.tool_calls or []
        if not calls:
            raise ValueError("Model did not call perform_action; cannot derive a decision.")
        args = json.loads(calls[0].function.arguments)

        if args.get("kind") == "finish":
            raw_outputs = {str(k): str(v) for k, v in dict(args.get("outputs") or {}).items()}
            output_sources: dict[str, TargetDescriptor] = {}
            observed_values: dict[str, str] = {}
            for output_name, element_ref in raw_outputs.items():
                output_sources[output_name] = resolve_target(elements, element_ref)
                observed_values[output_name] = current_value(elements, element_ref)
            return FinishDecision(
                output_sources=output_sources,
                observed_values=observed_values,
                summary=str(args.get("summary", "")),
                provider="groq",
                model=self._model,
            )

        action = _build_action(args, elements)
        return ActionDecision(
            action=action,
            reasoning=str(args.get("reasoning", "")),
            expected_postcondition=str(args.get("expected_postcondition", "")),
            provider="groq",
            model=self._model,
        )


def _load_default_prompt() -> str:
    prompt_path = Path(__file__).resolve().parent / "prompts" / "discovery_groq_v1.md"
    return prompt_path.read_text(encoding="utf-8")


__all__ = ["GroqLLMClient", "DEFAULT_MODEL"]
