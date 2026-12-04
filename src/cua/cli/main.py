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
import yaml
from playwright.sync_api import sync_playwright
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from rich.console import Console
from rich.table import Table

from cua.artifact.models import CapabilitySpec, InputParamSpec, ParamType, ReviewState
from cua.artifact.override import find_override
from cua.artifact.store import FilesystemArtifactStore
from cua.config.settings import get_settings
from cua.console.app import create_app as create_console_app
from cua.control.lease import LeaseStore
from cua.control.run_lock import RunLockBusyError, run_lock
from cua.discovery.checkpoint import DiscoveryCheckpoint, load_checkpoint
from cua.discovery.distill import distill
from cua.discovery.fallback_client import FallbackLLMClient
from cua.discovery.groq_client import DEFAULT_MODEL as GROQ_DEFAULT_MODEL
from cua.discovery.groq_client import GroqLLMClient
from cua.discovery.llm_client import DEFAULT_MODEL, DiscoveryLLM, LLMClient
from cua.discovery.loop import DiscoveryRun, run_discovery
from cua.evals.reliability import (
    ReliabilityReport,
    run_reliability_matrix,
    write_reliability_report,
)
from cua.evals.reliability import (
    parse_variation_token as _parse_variation_token,
)
from cua.evals.trajectory import (
    ScriptedOfflineLLM,
    build_trajectory_report,
    write_trajectory_report,
)
from cua.evidence.writer import EvidenceWriter
from cua.mcp_server.server import build_server
from cua.mock_target.app import create_app
from cua.mock_target.faults import VALID_FAULTS, set_default_fault
from cua.policy.models import RiskClass
from cua.replay.executor import (
    ParameterValidationError,
    ReplayBusinessOutcome,
    ReplayHardFailure,
    ReplayResult,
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
eval_app = typer.Typer(help="Model-free reliability and trajectory evaluation commands.")
app.add_typer(eval_app, name="eval")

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


_ENV_VAR_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ParameterBinding(BaseModel):
    """One operator-declared input parameter plus the value typed for it during the
    discovery run being saved (spec EXT-3, data-model.md). `value` is a literal for a
    non-secret binding, but for a `secret: true` binding it MUST be an environment-variable
    NAME — never the literal secret — mirroring `replay/executor.py::
    _resolve_secret_parameters()`'s existing symbolic-reference pattern exactly, so the same
    mental model applies on both the recording side and the replay side."""

    model_config = ConfigDict(frozen=True)

    name: str
    value: str
    type: ParamType = "string"
    secret: bool = False

    @model_validator(mode="after")
    def _secret_value_must_name_an_env_var(self) -> ParameterBinding:
        if self.secret and not _ENV_VAR_NAME_PATTERN.fullmatch(self.value):
            raise ValueError(
                f"secret binding {self.name!r} must name an environment variable "
                f"(got {self.value!r}) — never a literal value"
            )
        return self


def _parse_bind_token(token: str) -> ParameterBinding:
    """Parse one `--bind NAME=VALUE[:type[:secret]]` token (spec EXT-3, data-model.md)."""
    if "=" not in token:
        console.print(f"[red]--bind {token!r} must be NAME=VALUE[:type[:secret]][/red]")
        raise typer.Exit(code=2)
    name, rest = token.split("=", 1)
    value, *extra = rest.split(":")
    secret = "secret" in extra
    type_tokens = [t for t in extra if t != "secret"]
    param_type = type_tokens[0] if type_tokens else "string"
    try:
        return ParameterBinding.model_validate(
            {"name": name, "value": value, "type": param_type, "secret": secret}
        )
    except ValidationError as exc:
        console.print(f"[red]--bind {token!r}: {exc}[/red]")
        raise typer.Exit(code=2) from exc


def _load_bindings_file(path: Path) -> list[ParameterBinding]:
    """Parse a `--bindings-file` YAML list of the same shape `--bind` tokens produce (spec
    EXT-3, data-model.md)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(raw, list):
        console.print(f"[red]{path}: expected a YAML list of bindings[/red]")
        raise typer.Exit(code=2)
    try:
        return [ParameterBinding.model_validate(item) for item in raw]
    except ValidationError as exc:
        console.print(f"[red]{path}: {exc}[/red]")
        raise typer.Exit(code=2) from exc


def _resolve_bindings(
    bind: list[str], bindings_file: Path | None
) -> tuple[list[InputParamSpec], dict[str, str]]:
    """Merge `--bind` tokens and `--bindings-file` entries into the `input_parameters`/
    `parameter_bindings` arguments `distill()` already accepts (spec EXT-3)."""
    bindings = [_parse_bind_token(token) for token in bind]
    if bindings_file is not None:
        bindings.extend(_load_bindings_file(bindings_file))
    input_parameters = [
        InputParamSpec(name=b.name, type=b.type, required=True, secret=b.secret)
        for b in bindings
    ]
    parameter_bindings = {b.name: b.value for b in bindings}
    return input_parameters, parameter_bindings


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
    goal: str | None = typer.Option(None, help="Natural-language goal for the discovery run."),
    target_url: str | None = typer.Option(None, "--target-url", help="Target entry point."),
    name: str | None = typer.Option(None, help="Capability name (proposed if omitted)."),
    resume: str | None = typer.Option(
        None,
        "--resume",
        help=(
            "Resume a crashed discovery run by its RUN_ID, from its last checkpoint (spec "
            "EXT-5b). Mutually exclusive with --goal/--target-url/--name."
        ),
    ),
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
    bind: list[str] = typer.Option(
        [],
        "--bind",
        help=(
            "Repeatable NAME=VALUE[:type[:secret]] — declares a typed input parameter and "
            "the value typed for it during this run (spec EXT-3). A `secret` binding's VALUE "
            "is an environment-variable NAME, never the literal."
        ),
    ),
    bindings_file: Path | None = typer.Option(
        None,
        "--bindings-file",
        help=(
            "YAML list of {name, value, type, secret} bindings, merged with --bind (spec "
            "EXT-3)."
        ),
    ),
) -> None:
    """Run an LLM-driven discovery goal against a live target (User Story 1), or resume a
    crashed one from its last checkpoint (`--resume`, User Story 3 / spec EXT-5b)."""
    if resume is not None and (goal is not None or target_url is not None or name is not None):
        console.print(
            "[red]--resume is mutually exclusive with --goal/--target-url/--name (those "
            "come from the checkpoint).[/red]"
        )
        raise typer.Exit(code=2)
    if resume is None and (goal is None or target_url is None):
        console.print("[red]--goal and --target-url are required unless --resume is given.[/red]")
        raise typer.Exit(code=2)

    # Parsed up front — fail fast on a bad --bind/--bindings-file before paying the cost of
    # launching a live browser (spec EXT-3).
    input_parameters, parameter_bindings = _resolve_bindings(bind, bindings_file)

    settings = get_settings()
    if not settings.gemini_api_key:
        console.print(
            "[red]GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in "
            "(see quickstart.md). Every other command works without it.[/red]"
        )
        raise typer.Exit(code=2)

    checkpoint: DiscoveryCheckpoint | None = None
    if resume is not None:
        run_id = resume
        try:
            checkpoint = load_checkpoint(EVIDENCE_DIR / "runs" / run_id)
        except FileNotFoundError as exc:
            console.print(
                f"[red]No checkpoint found for run {run_id!r} "
                f"({EVIDENCE_DIR}/runs/{run_id}/checkpoint.json).[/red]"
            )
            raise typer.Exit(code=1) from exc
        goal = checkpoint.goal
        target_url = checkpoint.target_entry_point
        console.print(
            f"[cyan]Resuming {run_id} from step "
            f"{checkpoint.last_completed_step_index + 1}...[/cyan]"
        )
    else:
        run_id = f"discover-{uuid.uuid4().hex[:8]}"
    assert goal is not None and target_url is not None  # guaranteed by the checks above

    capability_name = name
    if capability_name is None:
        proposed = _slugify(goal)
        confirmed = typer.confirm(f'Use capability name "{proposed}"?', default=True)
        capability_name = proposed if confirmed else typer.prompt("Capability name")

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
    try:
        with run_lock(EVIDENCE_DIR, run_id=run_id):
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
                        resume_from=checkpoint,
                    )
                finally:
                    browser.close()
    except RunLockBusyError as exc:
        console.print(
            f"[red]Another run ({exc.holder.run_id!r}) is already using the shared browser "
            f"session. Try again once it finishes.[/red]"
        )
        raise typer.Exit(code=1) from exc

    evidence.write_result(
        {
            "stop_reason": run.stop_reason,
            "step_count": len(run.decisions),
            "redacted_field_count": run.redacted_field_count,
        }
    )

    if run.stop_reason != "goal_reached":
        console.print(f"[red]stop_reason: {run.stop_reason}[/red]")
        console.print(f"Evidence: {evidence.run_dir}")
        raise typer.Exit(code=1)

    # Input parameters are not inferred from a discovery run — the values the model typed
    # (e.g. "12345") are recorded as fixed action-template values, not substitutable
    # parameters, unless the operator declares which ones should be via --bind/
    # --bindings-file (spec EXT-3). This is honest present scope: FR-009 requires the
    # artifact to *express* typed input parameters where they exist, not that every
    # discovery run must produce one.
    spec = distill(
        run=run,
        name=capability_name,
        source_application="mock-legacy-cu-console",
        source_application_version=f"{institution}@1.0",
        input_parameters=input_parameters,
        parameter_bindings=parameter_bindings,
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
    try:
        with run_lock(EVIDENCE_DIR, run_id=run_id):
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
    except RunLockBusyError as exc:
        console.print(
            f"[red]Another run ({exc.holder.run_id!r}) is already using the shared browser "
            f"session. Try again once it finishes.[/red]"
        )
        raise typer.Exit(code=1) from exc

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


@eval_app.command("trajectory")
def eval_trajectory(
    goal: str = typer.Option(..., help="Natural-language goal for each discovery run."),
    target_url: str = typer.Option(..., "--target-url", help="Target entry point."),
    runs: int = typer.Option(
        10, "--runs", help="Number of discovery runs (N >= 10 for a baseline/comparison report)."
    ),
    offline: bool = typer.Option(
        False,
        "--offline",
        help=(
            "Substitute a scripted fake DiscoveryLLM for CI-cost-free, deterministic scorer "
            "testing. Never use this to produce a report cited as a baseline or comparison "
            "(FR-027/FR-028 require the real provider chain)."
        ),
    ),
    max_steps: int = typer.Option(40, help="Step budget per run."),
    timeout_seconds: int = typer.Option(300, help="Wall-clock timeout per run."),
    out: Path = typer.Option(Path("evidence/evals"), help="Directory to write the report under."),
) -> None:
    """Score discovery by its path, not just its ending (User Story 4, spec EXT-5c): run
    discovery for the same goal N times and report steps-to-goal median/spread, stop-reason
    distribution, goal-reached rate, and wasted-step count."""
    settings = get_settings()
    if not offline and not settings.gemini_api_key:
        console.print(
            "[red]GEMINI_API_KEY is not set. Either set it (see .env.example) or pass "
            "--offline to exercise the scorer with a scripted fake LLM.[/red]"
        )
        raise typer.Exit(code=2)

    policy_config = settings.load_allowlist()
    discovery_runs: list[DiscoveryRun] = []

    console.print(f"[cyan]Running {runs} discovery run(s) for goal {goal!r}...[/cyan]")
    for i in range(runs):
        run_id = f"trajectory-{uuid.uuid4().hex[:8]}"
        evidence = EvidenceWriter(EVIDENCE_DIR, run_id=run_id)

        llm_client: DiscoveryLLM
        if offline:
            llm_client = ScriptedOfflineLLM()
        else:
            assert settings.gemini_api_key is not None  # guaranteed by the check above
            gemini_client = LLMClient(api_key=settings.gemini_api_key, model=DEFAULT_MODEL)
            llm_client = gemini_client
            if settings.groq_api_key:
                # Same configured provider chain `cua discover` uses, constructed fresh per
                # run since fallback is sticky-per-run by design (beyond assignment scope —
                # see research.md "LLM provider fallback"); a baseline/comparison report
                # must reflect the real chain, not a Gemini-only stand-in that drops it.
                groq_client = GroqLLMClient(
                    api_key=settings.groq_api_key, model=GROQ_DEFAULT_MODEL
                )
                llm_client = FallbackLLMClient(primary=gemini_client, secondary=groq_client)

        try:
            with run_lock(EVIDENCE_DIR, run_id=run_id):
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=False)
                    page = browser.new_page()
                    adapter = PlaywrightAdapter(
                        page, run_id=run_id, screenshot_dir=evidence.run_dir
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
                            max_steps=max_steps,
                            timeout_seconds=float(timeout_seconds),
                        )
                    finally:
                        browser.close()
        except RunLockBusyError as exc:
            console.print(
                f"[red]Another run ({exc.holder.run_id!r}) is already using the shared "
                f"browser session. Try again once it finishes.[/red]"
            )
            raise typer.Exit(code=1) from exc

        evidence.write_result(
            {
                "stop_reason": run.stop_reason,
                "step_count": len(run.decisions),
                "redacted_field_count": run.redacted_field_count,
            }
        )
        discovery_runs.append(run)
        console.print(f"  run {i + 1}/{runs} ({run_id}): {run.stop_reason}")

    report = build_trajectory_report(
        discovery_runs, goal=goal, target_entry_point=target_url, offline=offline
    )
    json_path, md_path = write_trajectory_report(report, out)

    console.print(f"[green]goal_reached_rate: {report.goal_reached_rate:.2f}[/green]")
    console.print(f"steps_to_goal_median: {report.steps_to_goal_median}")
    console.print(f"steps_to_goal_p90: {report.steps_to_goal_p90}")
    console.print(f"wasted_step_total: {report.wasted_step_total}")
    console.print(f"Report: {json_path}, {md_path}")


@eval_app.command("reliability")
def eval_reliability(
    workflow: list[str] = typer.Option(
        [], "--workflow", help="Approved capability name to replay, repeatable."
    ),
    variation: list[str] = typer.Option(
        [],
        "--variation",
        help=(
            "An institution-override name, a FaultKind name, or "
            "'institution:fault' combined (spec EXT-4). Repeatable."
        ),
    ),
    repeats: int = typer.Option(3, "--repeats", help="Repeats per (workflow, variation)."),
    threshold: float = typer.Option(
        1.0,
        "--threshold",
        help=(
            "Minimum (success + business_outcome) / total to exit 0 (FR-038). Defaults to "
            "1.0 — every replayed combination must resolve cleanly unless relaxed."
        ),
    ),
    out: Path = typer.Option(Path("evidence/evals"), "--out", help="Directory for the report."),
) -> None:
    """Replay approved workflows across named UI variations with no LLM in the loop (User
    Story 7, spec EXT-4) — reusable as a CI reliability gate (FR-038)."""
    if not workflow:
        console.print("[red]At least one --workflow is required.[/red]")
        raise typer.Exit(code=2)

    store = _store()
    specs: list[CapabilitySpec] = []
    for name in workflow:
        try:
            spec = store.load(name)
        except FileNotFoundError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        if spec.review_state != ReviewState.APPROVED:
            console.print(
                f"[red]{name!r} is not approved — refusing to include a draft in a "
                f"reliability run.[/red]"
            )
            raise typer.Exit(code=2)
        specs.append(spec)

    try:
        variations = [_parse_variation_token(token) for token in variation]
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    if not variations:
        console.print("[red]At least one --variation is required.[/red]")
        raise typer.Exit(code=2)

    policy_config = get_settings().load_allowlist()

    def real_replay(
        spec: CapabilitySpec, override: object, run_id: str
    ) -> ReplayResult:
        with run_lock(EVIDENCE_DIR, run_id=run_id):
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=False)
                page = browser.new_page()
                adapter = PlaywrightAdapter(page, run_id=run_id, screenshot_dir=None)
                try:
                    return replay_capability(
                        spec,
                        parameters={},
                        adapter=adapter,
                        policy=policy_config,
                        institution_override=override,  # type: ignore[arg-type]
                    )
                finally:
                    browser.close()

    console.print(
        f"[cyan]Running {len(specs)} workflow(s) x {len(variations)} variation(s) x "
        f"{repeats} repeat(s)...[/cyan]"
    )
    try:
        report: ReliabilityReport = run_reliability_matrix(
            workflows=specs,
            variations=variations,
            repeats=repeats,
            threshold=threshold,
            capabilities_dir=CAPABILITIES_DIR,
            replay_fn=real_replay,
        )
    except RunLockBusyError as exc:
        console.print(
            f"[red]Another run ({exc.holder.run_id!r}) is already using the shared browser "
            f"session. Try again once it finishes.[/red]"
        )
        raise typer.Exit(code=1) from exc

    json_path, md_path = write_reliability_report(report, out)
    console.print(
        f"[green]overall_success_rate: {report.overall_success_rate:.2f}[/green] "
        f"(threshold {report.threshold})"
    )
    console.print(f"variations_tried: {[v.variation_id for v in report.variations_tried]}")
    console.print(f"Report: {json_path}, {md_path}")

    if not report.passed_threshold:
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


@app.command("mcp-serve")
def mcp_serve() -> None:
    """Run the assistant-facing MCP server over stdio (spec EXT-1) — the same local trust
    boundary as every other `cua` command, no additional login or token. Intended to be
    launched by an MCP client (Claude Desktop, Claude Code), not run interactively; see
    README.md "Connecting an AI assistant" for the exact client configuration."""
    server = build_server(
        capabilities_dir=CAPABILITIES_DIR,
        evidence_dir=EVIDENCE_DIR,
        allowlist=get_settings().load_allowlist(),
    )
    server.run("stdio")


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
