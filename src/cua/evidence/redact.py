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
_CREDENTIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+"),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),  # Google API key shape
    re.compile(r"\bAKIA[A-Za-z0-9]{12,}\b"),  # AWS access key shape
    re.compile(r"\b[A-Za-z0-9_-]{32,}\b"),  # generic long random token
)

# PII patterns.
_PII_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),  # email
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN-shaped
    re.compile(r"\b\d{3}[-.]\d{3}[-.]\d{4}\b"),  # phone-shaped
)

_ALL_PATTERNS = _CREDENTIAL_PATTERNS + _PII_PATTERNS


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
    checked against credential/PII patterns and against `secret_values` (exact values known
    to be bound to a parameter declared `secret: true`, per FR-031). Never mutates the input.
    Non-string, non-matching values (numbers, bools, plain strings) pass through unchanged.
    """
    frozen_secrets = frozenset(secret_values) if secret_values else frozenset()

    if isinstance(data, str):
        return _redact_string(data, frozen_secrets)
    if isinstance(data, dict):
        return {key: redact(value, secret_values=frozen_secrets) for key, value in data.items()}
    if isinstance(data, list):
        return [redact(item, secret_values=frozen_secrets) for item in data]
    if isinstance(data, tuple):
        return tuple(redact(item, secret_values=frozen_secrets) for item in data)
    return data
