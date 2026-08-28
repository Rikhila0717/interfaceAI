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


_TEXT_CAP = 120

_ALWAYS_SHOW_ROLES = frozenset(
    {"textbox", "searchbox", "checkbox", "radio", "combobox", "button", "link"}
)
# Interactive/actionable roles are always shown regardless of current name/text/value.
# Found live: an EMPTY textbox (no accessible_name, no text, no value — exactly the state
# every unfilled form field starts in) was being filtered out by an earlier, over-eager
# version of this function that treated "blank" as "decorative," breaking discovery on any
# form the model hadn't already typed into. A blank *interactive* control is not the same
# thing as a blank *structural* one (a "cell" role with no text really is decorative noise);
# only the latter is safe to skip when blank.


def _is_worth_showing(element: ObservedElement) -> bool:
    """Skip a genuinely blank, non-interactive element — no name, no text, no value, and
    not a role the model could act on regardless of content (a `cell`/`row`/`heading` with
    nothing in it really is decorative noise). Interactive roles (`_ALWAYS_SHOW_ROLES`) are
    never skipped even when blank, since an empty form field is exactly what the model needs
    to reference in order to fill it in."""
    if element.role in _ALWAYS_SHOW_ROLES:
        return True
    return bool(
        element.accessible_name
        or element.attributes.get("text")
        or element.attributes.get("value")
    )


def serialize_inventory(elements: list[ObservedElement]) -> list[dict[str, object]]:
    """The element inventory sent to the model's prompt — trimmed for token cost, found live
    to matter on Groq's constrained free-tier TPM budget (beyond-assignment-scope, see
    research.md "LLM provider fallback"). Two trims:
    - Skips genuinely blank, non-interactive elements — no accessible name, text, or value,
      and not an interactive role (`_is_worth_showing`/`_ALWAYS_SHOW_ROLES`). An empty
      textbox is NOT skipped — it's exactly what the model needs to reference to fill it in;
      only structural/decorative roles (a blank `cell`/`row`/`heading`) are dropped when
      blank. `ref` stays keyed to each element's ORIGINAL index into `elements`, never a
      compacted re-numbering — this must stay index-aligned with what
      `resolve_target()`/`current_value()` above use, which is itself the same `elements`
      list `PlaywrightAdapter.observe()`/`replay/` depend on; only the LLM-facing *view* is
      filtered, never the underlying `Observation.elements`.
    - Omits empty/default-valued keys (`accessible_name: null`, `value: ""`,
      `frame_path: []`) instead of always including them — an omitted key and an empty value
      carry the same information, so this is pure overhead, not a real trim.
    """
    serialized: list[dict[str, object]] = []
    for i, element in enumerate(elements):
        if not _is_worth_showing(element):
            continue
        entry: dict[str, object] = {"ref": f"e{i}", "role": element.role}
        if element.accessible_name:
            entry["accessible_name"] = element.accessible_name
        text = element.attributes.get("text", "")[:_TEXT_CAP]
        if text:
            entry["text"] = text
        value = element.attributes.get("value", "")
        if value:
            entry["value"] = value
        if element.frame_path:
            entry["frame_path"] = element.frame_path
        serialized.append(entry)
    return serialized


__all__ = ["resolve_target", "current_value", "serialize_inventory"]
