"""`redact()` — the single redaction function (Constitution Principle IV, V). Every write to
a log, an artifact, or an evidence file passes its payload through this function first;
there is no second redaction path anywhere in the system, and redaction happens before
write, never as a cleanup pass afterward."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

# Credential-shaped values: common vendor API-key prefixes, Bearer tokens, and generic
# long random-looking tokens. Deliberately specific enough that ordinary values (URLs,
# member IDs, short words) pass through unchanged.
#
# The generic long-token pattern deliberately excludes pure lowercase-hex strings (a
# negative lookahead below) — this codebase uses lowercase hex digests pervasively as
# non-secret, deterministic content-addressing identifiers (CapabilitySpec.content_hash,
# Observation.state_hash). Without this exclusion every such hash gets silently redacted,
# which actively hurts evidence usability (Constitution VIII) for zero security benefit,
# since these values are never secrets. A handful of real-world tokens are themselves
# lowercase-hex-only (some legacy API keys); this is a recorded trade-off favoring
# debuggable evidence over catching that narrower case, since our credential-shaped
# patterns above (Bearer/sk-/AIza/AKIA) and explicit `secret_values` already cover the
# actual secrets this system handles.
_CREDENTIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+"),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),  # Google API key shape
    re.compile(r"\bAKIA[A-Za-z0-9]{12,}\b"),  # AWS access key shape
    re.compile(r"\b(?![0-9a-f]{32,}\b)[A-Za-z0-9_-]{32,}\b"),  # generic long token, not plain hex
)

# PII patterns.
_PII_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),  # email
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN-shaped
    re.compile(r"\b\d{3}[-.]\d{3}[-.]\d{4}\b"),  # phone-shaped
)

_ALL_PATTERNS = _CREDENTIAL_PATTERNS + _PII_PATTERNS

# Secret input-parameter values resolved at replay time (spec FR-031) have no fixed shape a
# regex could recognize — a password could be anything. `register_secret_value()` lets a
# caller (currently `replay/executor.py`) mark one as unredactable-forever-in-this-process
# the moment it's resolved, so it reaches `redact()` — via `_redact_processor`'s structlog
# hook and `EvidenceWriter`'s JSON writes, both of which call `redact()` with no arguments —
# without either of those call sites needing to know secret values exist at all. One
# process-lifetime registry, like `mock_target/faults.py`'s session state: this is a
# single-session CLI tool, not a long-running multi-tenant server, so process-global state
# is the right scope, not a leak.
_registered_secrets: set[str] = set()


def register_secret_value(value: str) -> None:
    """Mark `value` as a secret to redact everywhere for the rest of this process."""
    if value:
        _registered_secrets.add(value)


def clear_registered_secrets() -> None:
    """Test/dev helper: clears all registered secret values."""
    _registered_secrets.clear()


def _redact_string(value: str, secret_values: frozenset[str]) -> str:
    if value in secret_values:
        return REDACTED
    redacted = value
    for pattern in _ALL_PATTERNS:
        redacted = pattern.sub(REDACTED, redacted)
    for secret in secret_values:
        if secret:
            redacted = redacted.replace(secret, REDACTED)
    return redacted


def redact(data: Any, *, secret_values: set[str] | frozenset[str] | None = None) -> Any:
    """Return a redacted copy of `data`. Recurses through dicts and lists; strings are
    checked against credential/PII patterns, against `secret_values` (an explicit,
    call-site-supplied set), and against every value passed to `register_secret_value()` so
    far in this process (exact values known to be bound to a parameter declared
    `secret: true`, per FR-031). Never mutates the input. Non-string, non-matching values
    (numbers, bools, plain strings) pass through unchanged.
    """
    frozen_secrets = frozenset(secret_values) if secret_values else frozenset()
    frozen_secrets |= _registered_secrets

    if isinstance(data, str):
        return _redact_string(data, frozen_secrets)
    if isinstance(data, dict):
        return {key: redact(value, secret_values=frozen_secrets) for key, value in data.items()}
    if isinstance(data, list):
        return [redact(item, secret_values=frozen_secrets) for item in data]
    if isinstance(data, tuple):
        return tuple(redact(item, secret_values=frozen_secrets) for item in data)
    return data


# Only these three keys of a `serialize_inventory()` entry are ever read by a human or
# retyped verbatim (spec EXT-2, research.md §3) — `ref`/`role`/`frame_path` are positional/
# structural signals the model needs to refer back to an element and are never redacted, so
# redacting them would break the model's ability to act on the very element it just read.
_INVENTORY_REDACTABLE_KEYS = ("text", "value", "accessible_name")


def redact_inventory(serialized: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Redact the model-bound element inventory immediately before it is embedded in a
    discovery prompt (spec FR-029, EXT-2). Operates on the already-serialized dicts
    `discovery/target_resolution.py::serialize_inventory()` produces — never on the
    `ObservedElement` objects themselves, which must stay unredacted for
    `resolve_target()`/`current_value()` to keep working (research.md §3). Returns a new list
    (the input is never mutated) plus a count of fields actually changed, which FR-031
    requires in the run summary."""
    redacted: list[dict[str, Any]] = []
    count = 0
    for entry in serialized:
        new_entry = dict(entry)
        for key in _INVENTORY_REDACTABLE_KEYS:
            value = new_entry.get(key)
            if isinstance(value, str):
                scrubbed = redact(value)
                if scrubbed != value:
                    count += 1
                new_entry[key] = scrubbed
        redacted.append(new_entry)
    return redacted, count
