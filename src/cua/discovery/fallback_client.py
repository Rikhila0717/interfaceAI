"""Sticky per-run fallback between two `DiscoveryLLM` implementations — beyond-assignment-
scope (maps to no requirement ID; see research.md "LLM provider fallback"). Added after
real Gemini free-tier `503`/`429` errors were hit mid-session during manual testing.

This module lives in `discovery/`, so it is permitted to import `google.genai.errors`
directly under Constitution Principle II — it needs the real exception types to catch only
genuine provider-level errors, never a bare `except Exception`. It otherwise depends only on
the `DiscoveryLLM` Protocol shape for both wrapped clients, not their concrete classes.
"""

from __future__ import annotations

from google.genai.errors import ClientError, ServerError

from cua.discovery.llm_client import DiscoveryLLM, DiscoveryTurn
from cua.surface.protocol import ObservedElement


class FallbackLLMClient:
    """Wraps a primary and secondary `DiscoveryLLM`. Fallback is STICKY per run: once the
    primary raises once, every subsequent `decide()` call in this client's lifetime goes
    straight to the secondary — never flip-flopping mid-run, since an artifact distilled
    from an inconsistent mix of decision-makers is harder to reason about. Only
    `google.genai.errors.ServerError`/`ClientError` trigger fallback, never a bare
    `except Exception`, so a bug in our own code is never silently rerouted and masked.
    """

    def __init__(self, *, primary: DiscoveryLLM, secondary: DiscoveryLLM) -> None:
        self._primary = primary
        self._secondary = secondary
        self._fell_back = False

    def decide(
        self,
        *,
        goal: str,
        elements: list[ObservedElement],
        screenshot_bytes: bytes,
        history_summary: str,
    ) -> DiscoveryTurn:
        if self._fell_back:
            return self._secondary.decide(
                goal=goal,
                elements=elements,
                screenshot_bytes=screenshot_bytes,
                history_summary=history_summary,
            )
        try:
            return self._primary.decide(
                goal=goal,
                elements=elements,
                screenshot_bytes=screenshot_bytes,
                history_summary=history_summary,
            )
        except (ServerError, ClientError):
            self._fell_back = True
            return self._secondary.decide(
                goal=goal,
                elements=elements,
                screenshot_bytes=screenshot_bytes,
                history_summary=history_summary,
            )


__all__ = ["FallbackLLMClient"]
