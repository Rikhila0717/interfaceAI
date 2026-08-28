"""`GroqLLMClient`: `max_retries` configuration, `groq.APIError` -> `LLMUnavailableError`
translation, and the multi-turn message restructuring for Groq's prefix-based prompt caching
(all beyond assignment scope — see research.md "LLM provider fallback"). The Groq SDK
boundary (`self._client.chat.completions.create`) is a test double throughout — no network,
no real Groq access."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest

from cua.discovery.groq_client import GroqLLMClient
from cua.discovery.llm_client import ActionDecision, LLMUnavailableError


def _rate_limit_error() -> groq.RateLimitError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(429, request=request)
    return groq.RateLimitError("rate limited", response=response, body=None)


def _fake_response(**kind_args: object) -> SimpleNamespace:
    tool_call = SimpleNamespace(function=SimpleNamespace(arguments=json.dumps(kind_args)))
    message = SimpleNamespace(tool_calls=[tool_call])
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class _FakeCompletions:
    def __init__(self, *, raises: Exception | None = None, response: object | None = None):
        self.raises = raises
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.raises is not None:
            raise self.raises
        return self.response


def _install_fake_completions(client: GroqLLMClient, completions: _FakeCompletions) -> None:
    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    client._client = fake_client  # type: ignore[assignment]


def test_max_retries_defaults_to_five() -> None:
    client = GroqLLMClient(api_key="fake")
    assert client._client.max_retries == 5


def test_exhausted_retries_raise_llm_unavailable_error_not_the_raw_groq_error() -> None:
    client = GroqLLMClient(api_key="fake")
    _install_fake_completions(client, _FakeCompletions(raises=_rate_limit_error()))

    with pytest.raises(LLMUnavailableError):
        client.decide(goal="do a thing", elements=[], screenshot_bytes=b"", history_summary="")


def test_a_non_api_error_is_never_caught_as_llm_unavailable() -> None:
    """Only `groq.APIError` (every retry already exhausted) triggers the translation — a
    bug in our own code must still surface as itself, never be masked as "provider down"."""
    client = GroqLLMClient(api_key="fake")
    _install_fake_completions(client, _FakeCompletions(raises=ValueError("a real bug")))

    with pytest.raises(ValueError, match="a real bug"):
        client.decide(goal="do a thing", elements=[], screenshot_bytes=b"", history_summary="")


def test_messages_are_structured_for_cache_stability_not_one_flat_string() -> None:
    """System prompt, then a stable "Goal: ..." message, then one message per bounded
    history line, then the (always-fresh) inventory last — never one concatenated blob,
    so Groq's automatic prefix caching can actually apply to the stable prefix."""
    client = GroqLLMClient(api_key="fake")
    completions = _FakeCompletions(
        response=_fake_response(
            kind="navigate", url="http://x/", reasoning="r", expected_postcondition="p"
        )
    )
    _install_fake_completions(client, completions)

    client.decide(
        goal="look up the balance",
        elements=[],
        screenshot_bytes=b"irrelevant",
        history_summary="Step 0: click — searched\nStep 1: type — entered id",
    )

    messages = completions.calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert messages[1] == {"role": "user", "content": "Goal: look up the balance"}
    assert messages[2] == {"role": "assistant", "content": "Step 0: click — searched"}
    assert messages[3] == {"role": "assistant", "content": "Step 1: type — entered id"}
    assert messages[4]["role"] == "user"
    assert "Current element inventory" in messages[4]["content"]
    # The screenshot is never sent - no currently-available Groq model accepts one.
    assert all("image_url" not in str(m.get("content")) for m in messages)


def test_empty_history_gets_a_first_step_placeholder_not_an_empty_message() -> None:
    client = GroqLLMClient(api_key="fake")
    completions = _FakeCompletions(
        response=_fake_response(
            kind="navigate", url="http://x/", reasoning="r", expected_postcondition="p"
        )
    )
    _install_fake_completions(client, completions)

    client.decide(goal="x", elements=[], screenshot_bytes=b"", history_summary="")

    messages = completions.calls[0]["messages"]
    assert messages[2] == {"role": "user", "content": "(nothing yet — this is the first step)"}


def test_successful_response_still_parses_into_a_real_decision() -> None:
    client = GroqLLMClient(api_key="fake")
    completions = _FakeCompletions(
        response=_fake_response(
            kind="navigate", url="http://x/", reasoning="go", expected_postcondition="there"
        )
    )
    _install_fake_completions(client, completions)

    turn = client.decide(goal="x", elements=[], screenshot_bytes=b"", history_summary="")

    assert isinstance(turn, ActionDecision)
    assert turn.action.kind == "navigate"
    assert turn.provider == "groq"
