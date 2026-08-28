"""`discovery/target_resolution.py`'s shared, provider-agnostic helpers: `resolve_target()`,
`current_value()`, and `serialize_inventory()`'s prompt-size trimming (added after a live run
found the untrimmed inventory contributing to Groq free-tier rate-limit exhaustion — beyond
assignment scope, see research.md "LLM provider fallback"). No network, no model access."""

from __future__ import annotations

from cua.discovery.target_resolution import current_value, resolve_target, serialize_inventory
from cua.surface.protocol import BoundingBox, ObservedElement


def _element(
    *,
    role: str = "textbox",
    accessible_name: str | None = None,
    text: str = "",
    value: str = "",
    frame_path: list[str] | None = None,
) -> ObservedElement:
    attrs: dict[str, str] = {}
    if text:
        attrs["text"] = text
    if value:
        attrs["value"] = value
    return ObservedElement(
        frame_path=frame_path or [],
        role=role,
        accessible_name=accessible_name,
        bounds=BoundingBox(x=0, y=0, width=10, height=10),
        attributes=attrs,
    )


def test_blank_structural_elements_are_skipped_but_ref_numbering_stays_aligned() -> None:
    """A blank `cell` — no accessible_name/text/value, and not an interactive role — is
    genuinely decorative noise, safe to skip. The ref of the element that DOES get shown
    must still point at its real index in the original list (index 2), since
    `resolve_target()`/`current_value()` index into that same list — never a compacted
    re-numbering."""
    elements = [
        _element(role="cell"),
        _element(role="cell"),
        _element(role="button", accessible_name="Search"),
    ]

    serialized = serialize_inventory(elements)

    assert len(serialized) == 1
    assert serialized[0]["ref"] == "e2"
    assert serialized[0]["accessible_name"] == "Search"
    # The ref still resolves correctly against the ORIGINAL (unfiltered) elements list.
    assert resolve_target(elements, "e2").label == "Search"


def test_blank_interactive_elements_are_never_skipped() -> None:
    """Regression: an EMPTY textbox/combobox/checkbox — no accessible_name, no text, no
    value, exactly the state every unfilled form field starts in — must still be shown.
    An earlier version of this filter treated "blank" as "decorative" for every role,
    which silently hid every not-yet-typed-into form field from the model, breaking
    discovery on any form (found live: a real discovery run couldn't reference the empty
    memberId textbox and picked the adjacent label cell instead)."""
    elements = [
        _element(role="textbox"),
        _element(role="combobox"),
        _element(role="checkbox"),
    ]

    serialized = serialize_inventory(elements)

    assert [entry["ref"] for entry in serialized] == ["e0", "e1", "e2"]
    assert [entry["role"] for entry in serialized] == ["textbox", "combobox", "checkbox"]


def test_empty_fields_are_omitted_not_sent_as_empty_values() -> None:
    element = _element(accessible_name="Member ID", text="", value="")

    serialized = serialize_inventory([element])

    entry = serialized[0]
    assert entry["accessible_name"] == "Member ID"
    assert "text" not in entry
    assert "value" not in entry
    assert "frame_path" not in entry


def test_non_empty_fields_are_all_present() -> None:
    element = _element(
        role="cell", accessible_name="Balance", text="220.10", value="220.10", frame_path=["f0"]
    )

    entry = serialize_inventory([element])[0]

    assert entry == {
        "ref": "e0",
        "role": "cell",
        "accessible_name": "Balance",
        "text": "220.10",
        "value": "220.10",
        "frame_path": ["f0"],
    }


def test_current_value_still_reads_from_the_original_unfiltered_list() -> None:
    elements = [_element(), _element(text="12345")]

    assert current_value(elements, "e1") == "12345"
