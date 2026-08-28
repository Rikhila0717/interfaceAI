"""The `cua` Typer CLI — the primary operator-facing interface (spec FR-042). Commands are
filled in as their owning user story lands; each not-yet-built command is a real, typed
stub that says so explicitly and exits non-zero, never a bare `pass`."""

from __future__ import annotations

import re
import uuid
import webbrowser
from pathlib import Path

import typer
import uvicorn
from playwright.sync_api import sync_playwright
from rich.console import Console
from rich.table import Table

from cua.artifact.models import CapabilitySpec, ReviewState
from cua.artifact.override import find_override
from cua.artifact.store import FilesystemArtifactStore
from cua.config.settings import get_settings
from cua.console.app import create_app as create_console_app
from cua.control.lease import LeaseStore
from cua.discovery.distill import distill
from cua.discovery.fallback_client import FallbackLLMClient
from cua.discovery.groq_client import DEFAULT_MODEL as GROQ_DEFAULT_MODEL
from cua.discovery.groq_client import GroqLLMClient
from cua.discovery.llm_client import DEFAULT_MODEL, DiscoveryLLM, LLMClient
from cua.discovery.loop import run_discovery
from cua.evidence.writer import EvidenceWriter
from cua.mock_target.app import create_app
from cua.mock_target.faults import VALID_FAULTS, set_default_fault
from cua.policy.models import RiskClass
from cua.replay.executor import (
    ParameterValidationError,
    ReplayBusinessOutcome,
    ReplayHardFailure,
    ReplaySuccess,
    replay_capability,
    validate_parameters,
)
from cua.surface.playwright_adapter import PlaywrightAdapter
from cua.surface.protocol import Action

app = typer.Typer(
    name="cua",
    help="Computer-use automation for legacy back-office applications.",
    no_args_is_help=True,
)
capabilities_app = typer.Typer(help="List, inspect, and approve saved capability artifacts.")
app.add_typer(capabilities_app, name="capabilities")
evidence_app = typer.Typer(help="View a run's structured log and evidence.")
app.add_typer(evidence_app, name="evidence")

console = Console()

CAPABILITIES_DIR = Path("capabilities")
EVIDENCE_DIR = Path("evidence")


def _not_yet_implemented(command: str, user_story: str) -> None:
    console.print(f"[yellow]`cua {command}` is not yet implemented ({user_story}).[/yellow]")
    raise typer.Exit(code=1)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "capability"


def _store() -> FilesystemArtifactStore:
    return FilesystemArtifactStore(base_dir=CAPABILITIES_DIR)


def _confirm_risky_action_interactively(action: Action, risk_class: RiskClass) -> bool:
    """The real human-confirmation gate for a risky/irreversible action during discovery
    (spec FR-029) — a blocking terminal prompt naming the action, not a silent auto-approve.

    `typer.confirm()` raises `click.exceptions.Abort` (not just returning `False`) if it
    hits EOF trying to read a response — e.g. stdin isn't a TTY. Left uncaught, that
    exception unwinds straight out of `discover()`, skipping `evidence.write_result()`
    entirely: the run's evidence directory is left with no `result.json` and no
    `risky_action_confirmation`/`discovery_finished` log events, even though
    `discovery/loop.py` already has a clean `policy_refused` stop for exactly this case
    (found live: a backgrounded/non-interactive `discover` invocation crashed here instead of
    recording that clean stop). Treating "could not obtain a confirmation" as "not confirmed"
    matches the prompt's own `default=False` and lets that existing graceful path run."""
    label = getattr(getattr(action, "target", None), "label", None) or action.kind
    try:
        return bool(
            typer.confirm(
                f"Risky/irreversible action ({risk_class}): {action.kind} on {label!r}. Proceed?",
                default=False,
            )
        )
    except (typer.Abort, EOFError):
        return False


@app.command()
def discover(
    goal: str = typer.Option(..., help="Natural-language goal for the discovery run."),
    target_url: str = typer.Option(..., "--target-url", help="Target entry point."),
    name: str | None = typer.Option(None, help="Capability name (proposed if omitted)."),
    institution: str = typer.Option("variant_a", help="Mock console variant to run against."),
    max_steps: int = typer.Option(40, help="Step budget."),
    timeout_seconds: int = typer.Option(300, help="Wall-clock timeout."),
    model: str | None = typer.Option(None, help="Override the default discovery model."),
    fallback_model: str | None = typer.Option(
        None,
        "--fallback-model",
        help=(
            "Override the default Groq fallback model (only used if GROQ_API_KEY is set; "
            "beyond assignment scope, see research.md)."
        ),
    ),
) -> None:
    """Run an LLM-driven discovery goal against a live target (User Story 1)."""
    settings = get_settings()
    if not settings.gemini_api_key:
        console.print(
            "[red]GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in "
            "(see quickstart.md). Every other command works without it.[/red]"
        )
        raise typer.Exit(code=2)

    capability_name = name
    if capability_name is None:
        proposed = _slugify(goal)
        confirmed = typer.confirm(f'Use capability name "{proposed}"?', default=True)
        capability_name = proposed if confirmed else typer.prompt("Capability name")

    run_id = f"discover-{uuid.uuid4().hex[:8]}"
    evidence = EvidenceWriter(EVIDENCE_DIR, run_id=run_id)
    policy_config = settings.load_allowlist()
    gemini_client = LLMClient(api_key=settings.gemini_api_key, model=model or DEFAULT_MODEL)
    llm_client: DiscoveryLLM = gemini_client
    if settings.groq_api_key:
        # Beyond assignment scope (maps to no requirement ID — see research.md "LLM
        # provider fallback"). Absent GROQ_API_KEY, behavior is unchanged: Gemini-only.
        groq_client = GroqLLMClient(
            api_key=settings.groq_api_key, model=fallback_model or GROQ_DEFAULT_MODEL
        )
        llm_client = FallbackLLMClient(primary=gemini_client, secondary=groq_client)
    lease_store = LeaseStore(EVIDENCE_DIR)

    console.print(f"[cyan]Starting discovery run {run_id}...[/cyan]")
    console.print(
        f"[cyan]If this run gets stuck, resolve it at `cua serve-console` → "
        f"/interventions/{run_id}[/cyan]"
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        page = browser.new_page()
        adapter = PlaywrightAdapter(
            page, run_id=run_id, screenshot_dir=evidence.run_dir, lease_store=lease_store
        )
        try:
            run = run_discovery(
                goal=goal,
                target_entry_point=target_url,
                run_id=run_id,
                adapter=adapter,
                llm_client=llm_client,
                evidence=evidence,
                policy=policy_config,
                confirm_risky_action=_confirm_risky_action_interactively,
                max_steps=max_steps,
                timeout_seconds=float(timeout_seconds),
                lease_store=lease_store,
            )
        finally:
            browser.close()

    evidence.write_result({"stop_reason": run.stop_reason, "step_count": len(run.decisions)})

    if run.stop_reason != "goal_reached":
        console.print(f"[red]stop_reason: {run.stop_reason}[/red]")
        console.print(f"Evidence: {evidence.run_dir}")
        raise typer.Exit(code=1)

    # Input parameters are not inferred from a discovery run — the values the model typed
    # (e.g. "12345") are recorded as fixed action-template values, not substitutable
    # parameters, until the operator (or a future CLI flag) declares which ones should be.
    # This is honest present scope, not a placeholder: FR-009 requires the artifact to
    # *express* typed input parameters where they exist, not that every discovery run must
    # produce one.
    spec = distill(
        run=run,
        name=capability_name,
        source_application="mock-legacy-cu-console",
        source_application_version=f"{institution}@1.0",
        input_parameters=[],
        store=_store(),
    )
    console.print("[green]stop_reason: goal_reached[/green]")
    console.print(f"Draft artifact: {CAPABILITIES_DIR}/{spec.name}/v{spec.version}.yaml")
    console.print(f"Evidence: {evidence.run_dir}")


@capabilities_app.command("list")
def capabilities_list(
    name: str | None = typer.Option(None, help="Filter to one capability name."),
    all_versions: bool = typer.Option(False, "--all-versions", help="Show every version."),
) -> None:
    """List saved capabilities (User Story 1)."""
    specs = _store().list()
    if name is not None:
        specs = [s for s in specs if s.name == name]
    if not all_versions:
        specs = _current_versions(specs)

    table = Table("Name", "Version", "Review State", "Source Application", "Created At")
    for spec in sorted(specs, key=lambda s: (s.name, s.version)):
        table.add_row(
            spec.name,
            str(spec.version),
            spec.review_state.value,
            spec.source_application,
            spec.created_at.isoformat(),
        )
    console.print(table)


def _current_versions(specs: list[CapabilitySpec]) -> list[CapabilitySpec]:
    """One row per name: the current approved version, or the latest draft if none is
    approved — same resolution rule `ArtifactStore.load(name, version=None)` uses."""
    by_name: dict[str, CapabilitySpec] = {}
    for spec in specs:
        current = by_name.get(spec.name)
        if current is None:
            by_name[spec.name] = spec
            continue
        spec_is_better = (spec.review_state == ReviewState.APPROVED) or (
            current.review_state != ReviewState.APPROVED and spec.version > current.version
        )
        if spec_is_better:
            by_name[spec.name] = spec
    return list(by_name.values())


@capabilities_app.command("show")
def capabilities_show(
    name: str, version: int | None = typer.Option(None, help="Specific version to show.")
) -> None:
    """Render a saved capability artifact for a human reviewer (User Story 1)."""
    try:
        spec = _store().load(name, version)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(f"[bold]{spec.name}[/bold] v{spec.version} ({spec.review_state.value})")
    console.print(f"Goal: {spec.goal_description}")
    console.print(f"Source: {spec.source_application} @ {spec.source_application_version}")
    console.print(f"Schema version: {spec.schema_version} | Content hash: {spec.content_hash}")

    console.print("\n[bold]Input parameters[/bold]")
    for param in spec.input_parameters:
        secret_tag = " [secret]" if param.secret else ""
        console.print(f"  - {param.name} ({param.type}){secret_tag}: {param.description}")

    console.print("\n[bold]Outputs[/bold]")
    for output in spec.outputs:
        console.print(f"  - {output.name} ({output.type}): {output.description}")

    console.print("\n[bold]Steps[/bold]")
    for step in spec.steps:
        confirmed = " [human-confirmed]" if step.human_confirmed_when_recorded else ""
        console.print(
            f"  {step.index}. {step.action_template.kind}{confirmed} "
            f"→ checkpoint: {step.checkpoint.description}"
        )

    console.print(f"\n[bold]Success condition[/bold]: {spec.success_condition.description}")

    if spec.known_outcomes:
        console.print("\n[bold]Known outcomes[/bold]")
        for outcome in spec.known_outcomes:
            console.print(f"  - {outcome.code}: {outcome.description}")


@capabilities_app.command("approve")
def capabilities_approve(
    name: str,
    version: int = typer.Option(..., help="Version to approve."),
    note: str | None = typer.Option(None, help="Reviewer note."),
) -> None:
    """Move a capability artifact from draft to approved — the sole path that can (User
    Story 1 / spec FR-048)."""
    store = _store()
    try:
        spec = store.load(name, version)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if spec.review_state == ReviewState.APPROVED:
        console.print(f"[yellow]{name} v{version} is already approved.[/yellow]")
        return

    store.approve(name, version, approved_by=note)
    console.print(f"[green]{name} v{version} approved.[/green]")


@app.command()
def replay(
    name: str,
    version: int | None = typer.Option(None, help="Specific version to replay."),
    institution: str | None = typer.Option(None, help="Institution override to apply."),
    param: list[str] = typer.Option([], "--param", help="key=value input parameter, repeatable."),
) -> None:
    """Deterministically replay a saved capability — no LLM in the loop (User Story 2)."""
    parameters: dict[str, object] = {}
    for item in param:
        key, sep, value = item.partition("=")
        if not sep:
            console.print(f"[red]Invalid --param {item!r}; expected key=value.[/red]")
            raise typer.Exit(code=2)
        parameters[key] = value

    store = _store()
    try:
        spec = store.load(name, version)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    override = None
    if institution is not None:
        override = find_override(CAPABILITIES_DIR, name=spec.name, institution_id=institution)
        if override is None:
            console.print(
                f"[yellow]No override registered for institution {institution!r} — "
                f"replaying {spec.name!r} natively (no patch applied).[/yellow]"
            )
        else:
            console.print(f"[cyan]Applying override for institution {institution!r}.[/cyan]")

    try:
        validate_parameters(spec, parameters)
    except ParameterValidationError as exc:
        console.print(f"[red]Invalid parameters: {exc}[/red]")
        raise typer.Exit(code=2) from exc

    run_id = f"replay-{uuid.uuid4().hex[:8]}"
    evidence = EvidenceWriter(EVIDENCE_DIR, run_id=run_id)
    policy_config = get_settings().load_allowlist()
    lease_store = LeaseStore(EVIDENCE_DIR)

    console.print(f"[cyan]Replaying {spec.name} v{spec.version} (run {run_id})...[/cyan]")
    console.print(
        f"[cyan]If this run gets stuck, resolve it at `cua serve-console` → "
        f"/interventions/{run_id}[/cyan]"
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        page = browser.new_page()
        adapter = PlaywrightAdapter(
            page, run_id=run_id, screenshot_dir=evidence.run_dir, lease_store=lease_store
        )
        try:
            result = replay_capability(
                spec,
                parameters=parameters,
                adapter=adapter,
                policy=policy_config,
                evidence=evidence,
                lease_store=lease_store,
                run_id=run_id,
                institution_override=override,
            )
        finally:
            browser.close()

    evidence.write_result(result)
    console.print(f"Evidence: {evidence.run_dir}")

    if isinstance(result, ReplaySuccess):
        console.print(f"[green]success[/green]: {result.outputs}")
        if result.drift_warnings:
            console.print(f"[yellow]drift warnings:[/yellow] {result.drift_warnings}")
        raise typer.Exit(code=0)
    if isinstance(result, ReplayBusinessOutcome):
        console.print(f"[yellow]business outcome[/yellow] {result.code}: {result.description}")
        raise typer.Exit(code=2)
    if isinstance(result, ReplayHardFailure):
        console.print(
            f"[red]hard failure[/red] at step {result.failed_step_index}: "
            f"expected {result.expected!r}, observed {result.observed!r} ({result.error})"
        )
        raise typer.Exit(code=1)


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
    """Run the operator escalation/approval console (User Story 4). Coordinates with a
    stuck `cua discover`/`cua replay` process purely through the `evidence/` directory both
    read and write — no shared memory, so this can run in a separate terminal/process."""
    console_app = create_console_app(evidence_dir=EVIDENCE_DIR, capabilities_dir=CAPABILITIES_DIR)
    console.print(f"[green]Serving operator console on http://127.0.0.1:{port}/[/green]")
    uvicorn.run(console_app, host="127.0.0.1", port=port)


@evidence_app.command("show")
def evidence_show(
    run_id: str,
    step: int | None = typer.Option(None, help="Open a specific step's screenshot."),
) -> None:
    """View a run's structured log and evidence."""
    run_dir = EVIDENCE_DIR / "runs" / run_id
    if not run_dir.is_dir():
        console.print(f"[red]No evidence directory for run {run_id!r} ({run_dir})[/red]")
        raise typer.Exit(code=1)

    log_path = run_dir / "log.jsonl"
    if log_path.is_file():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            console.print(line)
    else:
        console.print("[yellow](no log.jsonl found)[/yellow]")

    screenshots = sorted(p.name for p in run_dir.glob("step_*.png"))
    console.print(f"\nScreenshots: {screenshots or '(none)'}")

    if step is not None:
        target = run_dir / f"step_{step:04d}.png"
        if not target.is_file():
            console.print(f"[red]No screenshot for step {step}[/red]")
            raise typer.Exit(code=1)
        webbrowser.open(target.resolve().as_uri())


def main() -> None:
    app()


if __name__ == "__main__":
    main()
