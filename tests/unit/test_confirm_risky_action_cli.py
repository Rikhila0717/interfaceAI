"""The CLI's interactive risky-action confirmation gate (spec FR-029) must never crash the
whole `discover` process when it can't read a response — e.g. stdin isn't a TTY, as happens
running `cua discover` non-interactively/backgrounded. `typer.confirm()` raises
`click.exceptions.Abort` on EOF rather than returning `False`; left uncaught that exception
unwinds out of `discover()` in `cli/main.py`, skipping `evidence.write_result()` entirely and
losing the run's recorded outcome — even though `discovery/loop.py` already has a clean
`policy_refused` stop for a declined confirmation. No network, no model access, no real
browser: `typer.confirm` itself is monkeypatched to simulate the EOF."""

from __future__ import annotations

import pytest
import typer

from cua.cli.main import _confirm_risky_action_interactively
from cua.surface.protocol import ClickAction, TargetDescriptor, TargetSignal


def _submit_action() -> ClickAction:
    return ClickAction(
        target=TargetDescriptor(
            label="Submit",
            signals=[
                TargetSignal(kind="accessible_name", value="Submit", robustness_rank=0),
                TargetSignal(kind="dom_id", value="submitBtn", robustness_rank=1),
            ],
        )
    )


def test_eof_on_the_confirmation_prompt_is_treated_as_declined(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_abort(*args: object, **kwargs: object) -> bool:
        raise typer.Abort()

    monkeypatch.setattr(typer, "confirm", _raise_abort)

    result = _confirm_risky_action_interactively(_submit_action(), "risky_irreversible")

    assert result is False


def test_a_real_eof_error_is_also_treated_as_declined(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_eof(*args: object, **kwargs: object) -> bool:
        raise EOFError()

    monkeypatch.setattr(typer, "confirm", _raise_eof)

    result = _confirm_risky_action_interactively(_submit_action(), "risky_irreversible")

    assert result is False


def test_an_explicit_yes_still_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(typer, "confirm", lambda *args, **kwargs: True)

    result = _confirm_risky_action_interactively(_submit_action(), "risky_irreversible")

    assert result is True
