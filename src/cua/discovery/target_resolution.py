"""Element-ref resolution shared by every `DiscoveryLLM` implementation (Gemini's
`LLMClient` in `llm_client.py`, Groq's `GroqLLMClient` in `groq_client.py`).

Every provider's tool schema has the model refer to on-screen elements by a short
`element_ref` string (e.g. `"e5"`) from the numbered inventory sent in the prompt, never by a
full `TargetDescriptor` — models cannot be trusted to author several independent, ranked
identifying signals themselves. This module reconstructs the real, ranked, multi-signal
`TargetDescriptor` server-side from the `ObservedElement` the model pointed at, so robustness
(FR-008) never depends on the model supplying independent signals itself. Extracted from
`llm_client.py` (beyond-assignment-scope LLM-provider-fallback addition — see research.md
"LLM provider fallback") so it is defined once, not duplicated between providers.
"""

from __future__ import annotations

from cua.surface.protocol import ObservedElement, TargetDescriptor, TargetSignal


def resolve_target(elements: list[ObservedElement], ref: str) -> TargetDescriptor:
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


def current_value(elements: list[ObservedElement], ref: str) -> str:
    """The value/text currently shown at `ref`, for evidence/logging only (never what
    replay returns — replay always re-reads live via the resolved `TargetDescriptor`)."""
    try:
        index = int(ref.removeprefix("e"))
        element = elements[index]
    except (ValueError, IndexError):
        return ""
    return element.attributes.get("text") or element.attributes.get("value") or ""


__all__ = ["resolve_target", "current_value"]
