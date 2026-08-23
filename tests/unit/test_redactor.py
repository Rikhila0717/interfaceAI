"""Load-bearing test (Constitution Principle VII / Principle V): `redact()` is the single
function every log record, artifact write, and evidence write passes through. Redaction
happens before write, never as cleanup (spec FR-031)."""

from __future__ import annotations

from cua.evidence.redact import REDACTED, redact


def test_credential_shaped_value_is_redacted() -> None:
    result = redact({"header": "Authorization: Bearer sk-abcdef1234567890ABCDEF"})

    assert "sk-abcdef1234567890ABCDEF" not in str(result)
    assert REDACTED in result["header"]


def test_google_api_key_shaped_value_is_redacted() -> None:
    result = redact({"env": "GEMINI_API_KEY=AIzaSyD-abcdefghijklmnopqrstuvwxyz1234"})

    assert "AIzaSyD-abcdefghijklmnopqrstuvwxyz1234" not in str(result)


def test_email_pii_is_redacted() -> None:
    result = redact({"note": "contact jane.doe@example.com for access"})

    assert "jane.doe@example.com" not in str(result)
    assert REDACTED in result["note"]


def test_ssn_shaped_pii_is_redacted() -> None:
    result = redact({"note": "SSN on file: 123-45-6789"})

    assert "123-45-6789" not in str(result)


def test_value_bound_to_secret_parameter_is_redacted_even_without_matching_a_pattern() -> None:
    result = redact({"password": "hunter2"}, secret_values={"hunter2"})

    assert result["password"] == REDACTED


def test_non_secret_plain_values_pass_through_unchanged() -> None:
    payload = {
        "member_id": "12345",
        "url": "http://localhost:8000/members/12345",
        "action_kind": "click",
        "count": 3,
        "is_drift": False,
    }

    result = redact(payload)

    assert result == payload


def test_lowercase_hex_content_hash_is_not_redacted() -> None:
    """Regression test: a sha256 hexdigest (e.g. CapabilitySpec.content_hash,
    Observation.state_hash) is a deterministic, non-secret identifier used pervasively in
    this codebase — it must survive redaction untouched, or evidence/artifacts become
    silently unreadable for no security benefit."""
    state_hash = "a3f2c9e1b7d4506182f3a4b5c6d7e8f9a0b1c2d3e4f5061728394a5b6c7d8e9f"
    result = redact({"state_hash": state_hash, "content_hash": f"sha256:{state_hash}"})

    assert result["state_hash"] == state_hash
    assert result["content_hash"] == f"sha256:{state_hash}"


def test_redaction_is_recursive_through_nested_structures() -> None:
    payload = {
        "steps": [
            {"note": "email jane.doe@example.com"},
            {"headers": {"Authorization": "Bearer sk-abcdef1234567890ABCDEF"}},
        ]
    }

    result = redact(payload)

    assert "jane.doe@example.com" not in str(result)
    assert "sk-abcdef1234567890ABCDEF" not in str(result)


def test_redact_returns_a_new_structure_and_does_not_mutate_input() -> None:
    payload = {"note": "jane.doe@example.com"}

    result = redact(payload)

    assert payload["note"] == "jane.doe@example.com"
    assert result["note"] != payload["note"]
