"""Safe/reversible vs. risky/irreversible action classification (spec FR-028), driven by
accessibility-tree control semantics — the same accessible label the locator ladder already
resolves targets by (`TargetDescriptor.label`, derived from `accessible_name` — see
`discovery/llm_client.py::_resolve_target`), not markup attributes like `type="submit"`. The
shipped mock console deliberately uses `onclick` handlers instead of real submit inputs
(spec: "no test identifiers... inline event handlers"), so there is no such attribute to key
off; the accessible label is the one signal that survives that hostility."""

from __future__ import annotations

import re

from cua.policy.models import RiskClass
from cua.surface.protocol import Action, ClickAction, KeyPressAction, SelectAction, TypeAction

# Verbs that indicate a control commits an action with a real, hard-to-undo side effect —
# not merely navigating to a page or editing a field's contents in place. Deliberately a
# narrow, explicit list (Constitution IX: no abstraction beyond what a requirement demands)
# rather than a general-purpose intent classifier. "Open New Sub-Account" (navigates to a
# form) is intentionally NOT here — only the form's own "Submit" commits the account.
_RISKY_LABEL_PATTERN = re.compile(
    r"\b(submit|confirm|approve|transfer|withdraw|delete|remove|close|pay|send)\b",
    re.IGNORECASE,
)


def classify_risk(action: Action) -> RiskClass:
    """Classify one candidate action (spec FR-028). `read`/`navigate`/`wait` can never commit
    anything by themselves — reading extracts a value, it never performs the click/submit
    that would commit it — and are always `safe_reversible`. `click`/`type`/`select`/
    `key_press` are `risky_irreversible` only if their target's accessible label matches a
    known committing verb — typing into a field is reversible on its own; the button that
    submits it is not."""
    if not isinstance(action, ClickAction | TypeAction | SelectAction | KeyPressAction):
        return "safe_reversible"
    target = action.target
    if target is not None and _RISKY_LABEL_PATTERN.search(target.label):
        return "risky_irreversible"
    return "safe_reversible"


__all__ = ["classify_risk"]
