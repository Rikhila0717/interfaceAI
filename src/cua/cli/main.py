"""The `cua` Typer CLI — the primary operator-facing interface (spec FR-042). Commands are
filled in as their owning user story lands; each not-yet-built command is a real, typed
stub that says so explicitly and exits non-zero, never a bare `pass`."""

from __future__ import annotations

import typer
import uvicorn
from rich.console import Console

from cua.mock_target.app import create_app
from cua.mock_target.faults import VALID_FAULTS, set_default_fault

app = typer.Typer(
    name="cua",
    help="Computer-use automation for legacy back-office applications.",
    no_args_is_help=True,
)
capabilities_app = typer.Typer(help="List, inspect, and approve saved capability artifacts.")
app.add_typer(capabilities_app, name="capabilities")

console = Console()


def _not_yet_implemented(command: str, user_story: str) -> None:
    console.print(f"[yellow]`cua {command}` is not yet implemented ({user_story}).[/yellow]")
    raise typer.Exit(code=1)


@app.command()
def discover(
    goal: str = typer.Option(..., help="Natural-language goal for the discovery run."),
    target_url: str = typer.Option(..., "--target-url", help="Target entry point."),
    name: str | None = typer.Option(None, help="Capability name (proposed if omitted)."),
    institution: str = typer.Option("variant_a", help="Mock console variant to run against."),
    max_steps: int = typer.Option(40, help="Step budget."),
    timeout_seconds: int = typer.Option(300, help="Wall-clock timeout."),
    model: str | None = typer.Option(None, help="Override the default discovery model."),
) -> None:
    """Run an LLM-driven discovery goal against a live target. (User Story 1)"""
    del goal, target_url, name, institution, max_steps, timeout_seconds, model
    _not_yet_implemented("discover", "User Story 1")


@capabilities_app.command("list")
def capabilities_list(
    name: str | None = typer.Option(None, help="Filter to one capability name."),
    all_versions: bool = typer.Option(False, "--all-versions", help="Show every version."),
) -> None:
    """List saved capabilities. (User Story 1)"""
    del name, all_versions
    _not_yet_implemented("capabilities list", "User Story 1")


@capabilities_app.command("show")
def capabilities_show(
    name: str, version: int | None = typer.Option(None, help="Specific version to show.")
) -> None:
    """Render a saved capability artifact. (User Story 1)"""
    del name, version
    _not_yet_implemented("capabilities show", "User Story 1")


@capabilities_app.command("approve")
def capabilities_approve(
    name: str,
    version: int = typer.Option(..., help="Version to approve."),
    note: str | None = typer.Option(None, help="Reviewer note."),
) -> None:
    """Move a capability artifact from draft to approved. (User Story 1)"""
    del name, version, note
    _not_yet_implemented("capabilities approve", "User Story 1")


@app.command()
def replay(
    name: str,
    version: int | None = typer.Option(None, help="Specific version to replay."),
    institution: str | None = typer.Option(None, help="Institution override to apply."),
    param: list[str] = typer.Option([], "--param", help="key=value input parameter, repeatable."),
) -> None:
    """Deterministically replay a saved capability — no LLM in the loop. (User Story 2)"""
    del name, version, institution, param
    _not_yet_implemented("replay", "User Story 2")


@app.command("serve-mock")
def serve_mock(
    institution: str = typer.Option("variant_a", help="Which console variant to serve."),
    port: int = typer.Option(8000, help="Port to listen on."),
    fault: str | None = typer.Option(
        None, help="Initial fault-injection default for new sessions."
    ),
) -> None:
    """Run the mock legacy servicing console (spec FR-043–FR-047)."""
    if fault is not None:
        if fault not in VALID_FAULTS:
            valid = ", ".join(sorted(VALID_FAULTS))
            console.print(f"[red]Unknown fault {fault!r}. Valid values: {valid}[/red]")
            raise typer.Exit(code=2)
        set_default_fault(fault)  # type: ignore[arg-type]

    mock_app = create_app(institution=institution)
    console.print(f"[green]Serving {institution} mock console on http://127.0.0.1:{port}/[/green]")
    uvicorn.run(mock_app, host="127.0.0.1", port=port)


@app.command("serve-console")
def serve_console(port: int = typer.Option(8100, help="Port to listen on.")) -> None:
    """Run the operator escalation/approval console. (User Story 4)"""
    del port
    _not_yet_implemented("serve-console", "User Story 4")


@app.command()
def evidence(
    run_id: str,
    step: int | None = typer.Option(None, help="Open a specific step's screenshot."),
) -> None:
    """View a run's structured log and evidence."""
    del run_id, step
    _not_yet_implemented("evidence show", "Foundational (evidence writer exists; CLI view pending)")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
