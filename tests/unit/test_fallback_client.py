"""`FallbackLLMClient`'s sticky per-run fallback logic (beyond assignment scope — maps to no
requirement ID, see research.md "LLM provider fallback"). Tested against two fake
`DiscoveryLLM` clients — no network, no real Gemini/Groq access."""

from __future__ import annotations

from google.genai.errors import ServerError

from cua.discovery.fallback_client import FallbackLLMClient
from cua.discovery.llm_client import ActionDecision, DiscoveryTurn, FinishDecision
from cua.surface.protocol import ClickAction, ObservedElement, TargetDescriptor, TargetSignal


def _target() -> TargetDescriptor:
    return TargetDescriptor(
        label="Submit",
        signals=[
            TargetSignal(kind="accessible_name", value="Submit", robustness_rank=0),
            TargetSignal(kind="dom_id", value="submitBtn", robustness_rank=1),
        ],
    )


def _decision(*, provider: str, model: str) -> ActionDecision:
    return ActionDecision(
        action=ClickAction(target=_target()),
        reasoning="clicking submit",
        expected_postcondition="form submitted",
        provider=provider,
        model=model,
    )


class _AlwaysRaisesGemini:
    """Stands in for `LLMClient`: every call raises a genuine provider-level error."""

    def __init__(self) -> None:
        self.calls = 0

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        self.calls += 1
        raise ServerError(503, {"error": {"message": "model overloaded"}})


class _AlwaysSucceedsGroq:
    """Stands in for `GroqLLMClient`: always returns a decision, never raises."""

    def __init__(self) -> None:
        self.calls = 0

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        self.calls += 1
        return _decision(provider="groq", model="meta-llama/llama-4-scout-17b-16e-instruct")


class _SucceedsOnceThenRaisesGemini:
    """A primary that works on its first call, then starts failing — proves fallback is
    only entered once an actual failure occurs, not eagerly on the first call."""

    def __init__(self) -> None:
        self.calls = 0

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        self.calls += 1
        if self.calls == 1:
            return _decision(provider="gemini", model="gemini-flash-latest")
        raise ServerError(503, {"error": {"message": "model overloaded"}})


def _decide(client: FallbackLLMClient) -> DiscoveryTurn:
    return client.decide(
        goal="submit the form",
        elements=[],
        screenshot_bytes=b"",
        history_summary="",
    )


def test_falls_back_to_secondary_after_primary_raises_a_server_error() -> None:
    primary = _AlwaysRaisesGemini()
    secondary = _AlwaysSucceedsGroq()
    client = FallbackLLMClient(primary=primary, secondary=secondary)

    turn = _decide(client)

    assert isinstance(turn, ActionDecision)
    assert turn.provider == "groq"
    assert turn.model == "meta-llama/llama-4-scout-17b-16e-instruct"
    assert primary.calls == 1
    assert secondary.calls == 1


def test_fallback_is_sticky_for_the_rest_of_the_run() -> None:
    """Once the primary has failed once, every later call goes straight to the secondary —
    never flip-flopping back to a primary that might have recovered mid-run."""
    primary = _SucceedsOnceThenRaisesGemini()
    secondary = _AlwaysSucceedsGroq()
    client = FallbackLLMClient(primary=primary, secondary=secondary)

    first = _decide(client)
    second = _decide(client)
    third = _decide(client)

    assert isinstance(first, ActionDecision)
    assert first.provider == "gemini"
    assert isinstance(second, ActionDecision)
    assert second.provider == "groq"
    assert isinstance(third, ActionDecision)
    assert third.provider == "groq"

    # Primary was tried on call 1 (succeeded) and call 2 (raised, triggering fallback) —
    # never again on call 3, proving stickiness rather than a per-call retry.
    assert primary.calls == 2
    assert secondary.calls == 2


def test_primary_used_throughout_when_it_never_fails() -> None:
    class _AlwaysSucceedsGemini:
        def __init__(self) -> None:
            self.calls = 0

        def decide(
            self,
            *,
            goal: str,
            elements: list[ObservedElement],
            screenshot_bytes: bytes,
            history_summary: str,
        ) -> DiscoveryTurn:
            self.calls += 1
            return _decision(provider="gemini", model="gemini-flash-latest")

    primary = _AlwaysSucceedsGemini()
    secondary = _AlwaysSucceedsGroq()
    client = FallbackLLMClient(primary=primary, secondary=secondary)

    _decide(client)
    turn = _decide(client)

    assert isinstance(turn, ActionDecision)
    assert turn.provider == "gemini"
    assert primary.calls == 2
    assert secondary.calls == 0


def test_finish_decision_carries_provider_and_model_through_fallback() -> None:
    class _RaisesThenFinishesGroq:
        def decide(
            self,
            *,
            goal: str,
            elements: list[ObservedElement],
            screenshot_bytes: bytes,
            history_summary: str,
        ) -> DiscoveryTurn:
            return FinishDecision(
                output_sources={},
                observed_values={},
                summary="done",
                provider="groq",
                model="meta-llama/llama-4-scout-17b-16e-instruct",
            )

    primary = _AlwaysRaisesGemini()
    secondary = _RaisesThenFinishesGroq()
    client = FallbackLLMClient(primary=primary, secondary=secondary)

    turn = _decide(client)

    assert isinstance(turn, FinishDecision)
    assert turn.provider == "groq"


def test_a_non_provider_exception_is_never_caught_as_a_fallback_trigger() -> None:
    """Only `google.genai.errors.ServerError`/`ClientError` trigger fallback — never a bare
    `except Exception` that would silently reroute and mask a bug in our own code."""

    class _RaisesValueError:
        def decide(
            self,
            *,
            goal: str,
            elements: list[ObservedElement],
            screenshot_bytes: bytes,
            history_summary: str,
        ) -> DiscoveryTurn:
            raise ValueError("Model referenced unknown element_ref 'e99'")

    primary = _RaisesValueError()
    secondary = _AlwaysSucceedsGroq()
    client = FallbackLLMClient(primary=primary, secondary=secondary)

    try:
        _decide(client)
        raise AssertionError("expected ValueError to propagate, not be swallowed")
    except ValueError:
        pass

    assert secondary.calls == 0
