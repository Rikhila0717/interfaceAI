# Phase 0 Research: Agent Harness Upgrade

Each entry: **Decision** / **Rationale** / **Alternatives considered**. These resolve every
open design question the spec and the user's technical brief left for planning; none require
a `[NEEDS CLARIFICATION]` marker in `spec.md` (the spec's own clarification session already
resolved the three ambiguities that *did* need a human decision — trust boundary, hook
ordering, wasted-step definition — these research entries work within those answers).

## 1. MCP SDK and transport (EXT-1)

**Decision**: Official `mcp` Python SDK, `FastMCP` high-level API, stdio transport only. One
new Typer command, `cua mcp-serve`, that constructs the `FastMCP` app and calls its stdio run
loop — the same "one more long-lived local process" shape `cua serve-mock`/`cua serve-console`
already establish.

**Rationale**: Claude Desktop and Claude Code both launch MCP servers as a local subprocess
over stdio; network transport is a different (and explicitly out-of-scope — "network-exposed
authentication") deployment model this feature does not need. `FastMCP`'s decorator-based tool
registration gives typed input/output (pydantic models), matching Constitution Principle I with
no hand-rolled JSON-RPC.

**Alternatives considered**: Hand-rolling the protocol — rejected, pure reinvention with no
safety benefit. SSE/HTTP transport — rejected as out of scope (would require the
network-exposed-authentication work the spec explicitly excludes). A second, home-grown
RPC shape instead of MCP — rejected because the entire point of EXT-1 is interoperating with
Claude Desktop/Claude Code's existing MCP client, not inventing a new protocol they don't speak.

## 2. Cross-process "busy" enforcement (EXT-1, FR-011)

**Decision**: A plain, filesystem-based exclusive lock file, `evidence/.active_run.lock`,
acquired via atomic exclusive file creation (`os.open(path, os.O_CREAT | os.O_EXCL)`) at the
start of any browser-using run — `cua discover`, `cua replay`, and `replay_workflow`'s
invocation inside `mcp_server` all acquire it the same way, through one shared helper,
`control/run_lock.py`. The lock is released in a `finally` block (or, if the holding process
died without releasing it, is treated as stale and reclaimed using the same liveness check
`LeaseStore` doesn't need but a crash-tolerant lock does — see below). A failed acquisition is
reported as a typed `busy` result by the MCP tool, and as a clear, non-zero-exit CLI message by
`cua discover`/`cua replay`.

**Rationale**: `cua discover` and `cua replay` each launch their *own* Playwright browser
instance per invocation today — there is no existing single long-lived shared browser process
to lock. What FR-011 actually requires is "at most one browser-using run active at a time,"
and that guarantee must hold across *separate OS processes* (a long-lived `cua mcp-serve`
process and a one-shot local `cua replay` invocation are never the same process), so an
in-process `asyncio.Lock` inside `mcp_server` alone is insufficient — it would only serialize
concurrent MCP tool calls against each other, not against a concurrent local CLI run. A
filesystem lock file is the smallest mechanism that works across processes without adding
infrastructure (Constitution IX), and it reuses the exact pattern (`evidence/` as the
coordination point) `LeaseStore` already established for discovery/replay ↔ console
coordination.

**Crash tolerance**: the lock file's content is the holder's PID and a timestamp; a stale lock
(PID no longer running) is reclaimed automatically rather than wedging the system open forever
after a crash — the same spirit as `SurfaceUnavailableError` handling elsewhere in this
codebase (never let a dead process leave a permanent blocking artifact).

**Alternatives considered**: An `asyncio.Lock` inside `mcp_server` only — rejected, doesn't
cover CLI-vs-CLI or CLI-vs-assistant collisions (FR-011 explicitly names both). A real lock
manager (e.g., a lightweight pidfile library) — rejected as an unjustified dependency; the
exclusive-create-plus-staleness-check pattern is a handful of lines and needs no library.
A database row as the lock — rejected outright by Constitution IX.

## 3. Pre-model redaction without corrupting live target resolution (EXT-2)

**Decision**: Redact a *copy* of each step's observation inventory — specifically, the `text`,
`value`, and `accessible_name` fields of each serialized element — through the existing
`redact()` function, immediately before that inventory is embedded in the prompt sent to the
model. `ref`, `role`, and `frame_path` are never redacted (they are positional/structural, used
by the model only to refer back to an element, never by a human to read a value). The ORIGINAL,
unredacted `Observation.elements` list continues to flow into `resolve_target()`/
`current_value()`/`adapter.act()` exactly as today — nothing about live element targeting,
clicking, or typing changes. A new small helper, `redact_inventory(serialized: list[dict]) ->
tuple[list[dict], int]` in `evidence/redact.py`, wraps the already-serialized inventory
dicts (the same shape `discovery/target_resolution.py::serialize_inventory()` already produces)
and returns both the redacted copy and a count of fields actually changed — the count `FR-031`
requires in the run summary. The call site sits in `discovery/loop.py`, right before
`llm_client.decide(...)` (per the brief's instruction), operating on the *serialized* view, not
on the `elements` objects themselves — so the single call site the brief asked for is preserved,
without threading a second elements list through the `DiscoveryLLM` Protocol.

**Rationale**: `resolve_target()` builds a control's `TargetDescriptor` from the *same*
`ObservedElement.attributes` that would be redacted — including a `role_and_text` signal
(`PlaywrightAdapter._locator_for_signal`) that becomes a literal `get_by_role(role,
name=text)` accessibility-name lookup against the *live* page. If the text fed into that
lookup were already replaced with `"[REDACTED]"`, the live lookup would search for an element
whose accessible name is literally the string `"[REDACTED]"` — which doesn't exist on the real
page — breaking the very action FR-030 requires to keep working. Redacting only the
already-serialized, model-bound copy (never the `ObservedElement` objects used for resolution)
satisfies FR-029 ("scrubbed before... sent to the model") while leaving FR-030 ("the agent MUST
remain able to complete its goal") structurally unaffected — the model-bound view and the
action-resolution view are different values built from the same source, not the same value used
twice.

**History summary redaction**: `_bounded_history_summary()` resends each step's `reasoning`
text (the model's own prior stated reasoning, which can restate a value it just typed or read)
on every subsequent call — this is also "sent to the model" and must go through the same
`redact()` call before being included in a future prompt. Each `DiscoveryDecision.reasoning`
string is redacted at the same call site, immediately before `_bounded_history_summary()`'s
output is passed to `decide()`, using the identical `redact()` function (not a second rule set).

**Residual, declared limitation**: if an element's *only* identifying signal available to
`resolve_target()` is its own text (no `dom_id`, no `name` attribute, no `accessible_name` —
the lowest-ranked `role_and_text` fallback) *and* that text happens to match a credential/PII
pattern or an exact previously-registered secret, redaction does not corrupt that signal
(because resolution runs on the unredacted original), so this case is actually unaffected —
there is no live-breakage scenario introduced by this design, only the already-existing,
documented residual gap that `redact()` is pattern/registered-value based, not a general
business-data classifier (e.g., an un-pattern-shaped account balance is not redacted from the
model-bound view either, matching exactly what today's log/artifact redaction already does or
doesn't catch — "the same single set of rules used everywhere else," per the spec, not a new,
stricter one).

**Secret-field-declared-before-discovery gap**: this residual gap (documented in
`discovery/distill.py` and `/REPORT.md` Cuts — a parameter can only be registered as secret
*after* a run, via `parameter_bindings`, not declared before one starts) is **not** closed by
this work and is **not** expected to fall out naturally from it: EXT-2's redaction is
pattern/registered-secret based and runs regardless of whether a field will later be declared
an input parameter at all, so it provides no new mechanism for pre-declaring a field as secret
before a run starts. This will be recorded as a still-open gap in `/REPORT.md` Cuts at
implementation time, per the spec's instruction to record the outcome "either way."

**Alternatives considered**: Redacting the `ObservedElement` list itself before it reaches
`decide()` — rejected per the breakage above. Extending the `DiscoveryLLM` Protocol with a
second "original elements" parameter purely to avoid that breakage — rejected as unnecessary
complexity (Constitution IX): the already-serialized-copy approach gets the same safety
property with no Protocol change and no second code path through either provider client.
Redacting screenshot pixels — out of scope; the spec's "fields redacted" count and FR-029's
"page observation" are about the structured element inventory, not raw image bytes, and no
acceptance scenario requires pixel redaction.

## 4. Hook chain design (EXT-5a)

**Decision**: `harness/hooks.py` defines:

```text
HookDecision = Allow | Deny(reason: str)
class ToolCallHook(Protocol):
    name: str
    priority: int
    def pre(self, action, context) -> HookDecision: ...
    def post(self, action, result, context) -> None: ...
class HookChain:
    def register(self, hook: ToolCallHook) -> None: ...
    def run_pre(self, action, context) -> HookDecision: ...   # ascending priority; first Deny wins
    def run_post(self, action, result, context) -> None: ...   # ascending priority; failures are swallowed-but-logged except for the audit hook itself
```

Three built-in hooks ship with fixed default priorities (`SAFETY = 0`, `REDACTION = 10`,
`AUDIT_LOG = 20` — ascending, so the allowlist/risk gate always runs before anything else
could act on a since-redacted or since-logged view of the action). Each built-in hook's `pre`/
`post` body is a one-line delegation to the existing `policy.authorize()`, `evidence.redact()`,
and the existing audit-log writer (`EvidenceWriter.log_event`) respectively — no logic is
duplicated out of those functions into the hook. `discovery/loop.py` and `replay/executor.py`
are edited once, now, to call `hook_chain.run_pre(...)`/`run_post(...)` at the points where they
currently call `authorize(...)` and `evidence.log_event(...)` directly — this one-time rewiring
is not what FR-018 forbids; FR-018 forbids a *future* hook addition requiring a further edit to
either loop, which registering a new `ToolCallHook` with a chosen `priority` satisfies without
touching `loop.py`/`executor.py` again.

**Fail-closed semantics**: `run_pre()` wraps each hook's `pre()` call in a `try/except
Exception`; a raised exception is treated identically to that hook returning `Deny` (FR-019).
Equal-priority hooks run in registration order (deterministic tie-break, per the spec's resolved
Edge Case).

**Rationale**: This matches the brief's explicit architecture (`pre(action, context) ->
Allow | Deny`, `post`, ordered chain, delegate to existing implementations, fail-closed) and
the spec's resolved clarification (explicit numeric priority, ascending, fixed built-in
defaults). Keeping `harness/` free of any LLM import means `replay/executor.py` — which must
stay importable with no path to `discovery/` or an LLM SDK — can depend on it with the
determinism boundary test unaffected (it already scans transitively, so `harness/` simply must
never import `discovery/` or an LLM provider SDK, which it has no reason to).

**Alternatives considered**: A single ordered list of plain callables instead of a typed
Protocol — rejected, Principle I requires a typed contract at this boundary, and a bare
callable can't carry a stable `name`/`priority` for diagnostics. Letting a hook silently no-op
on its own exception — rejected outright by FR-019.

## 5. Discovery checkpoint and resume (EXT-5b)

**Decision**: `discovery/checkpoint.py` defines a frozen pydantic `DiscoveryCheckpoint`
(`run_id`, `goal`, `target_entry_point`, `last_completed_step_index`, bounded recent decision
history — the same `HISTORY_WINDOW` already used for prompting, remaining `max_steps`/
`timeout_seconds` budgets, `paused_seconds`, and the current `lease.json`/`intervention.json`
state if any — those already live under `evidence/runs/<run_id>/`, so the checkpoint only needs
to *reference* them, not duplicate them). After every completed step in `run_discovery()`'s
loop, the checkpoint is passed through `redact()` and written atomically: write to
`checkpoint.json.tmp` in the same directory, then `os.replace()` to `checkpoint.json` — so a
crash mid-write never leaves a half-written, unreadable checkpoint behind. `cua discover
--resume RUN_ID` loads the checkpoint, relaunches a fresh `SurfaceAdapter` (a crashed browser
cannot itself be resumed — it must be relaunched), navigates to the checkpoint's last-known
`url`, re-observes, and compares the fresh `Observation.state_hash` against the checkpoint's
recorded one; on a mismatch, it raises an `InterventionRequest` (reason:
`"no_progress"`-adjacent, a human-decision request) exactly as the existing dead-end escalation
path does, rather than guessing and continuing (FR-024). On a match, `run_discovery()` resumes
its `while True:` loop from `last_completed_step_index + 1`, with its decision history,
remaining budgets, and `paused_seconds` restored from the checkpoint rather than reset.

**Rationale**: Reuses every existing primitive (`redact()`, `InterventionRequest`/
`LeaseStore`, `Observation.state_hash`, the existing stop-reason vocabulary) instead of
inventing new state-matching logic — a genuinely new state-hash mismatch is handled exactly
like every other "can't safely proceed, ask a human" case already in this codebase, not a
fourth escalation mechanism. Atomic write (temp file + rename) is the standard no-partial-write
pattern and needs no new dependency.

**Alternatives considered**: Checkpointing on a timer instead of after every completed step —
rejected; a step is already the unit of "progress" everywhere else in this system (stop
reasons, evidence snapshots), and checkpointing on a different cadence would make "resumable
from its last *completed step*" (FR-020's exact wording) not literally true. Trying to keep the
crashed browser's session/tab alive for resume — rejected; `SurfaceUnavailableError`'s own
docstring already establishes that a dead surface cannot be handed back, only relaunched.

## 6. Reliability measurement variants (EXT-4)

**Decision**: `evals/reliability.py` replays a chosen set of approved `CapabilitySpec`s against
a chosen set of named `UIVariation`s, each a combination of: (a) an existing
`InstitutionOverride` (relabeled controls / reordered fields — the mechanism `R7.2` already
built and proved against `variant_b`), and (b) a new, orthogonal *fault* or *timing* dimension
layered on top via `mock_target/faults.py`'s existing `set_session_fault()`/the six existing
`FaultKind`s, plus one new `slow_load` timing variant already present in that enum (it exists
today but is not yet exercised by any automated test — this command is its first consumer).
Variants are named and recorded explicitly (`institution_id` + `fault` + repeat index/seed), so
the report's "variations tried" list (FR-039) is the literal cross-product actually executed,
never a broader implied claim.

**Rationale**: Reuses two mechanisms that already exist and are already proven (institution
overrides, session fault injection) rather than building a third, parallel variation system —
Constitution IX. Importing only `replay/` and `mock_target/` (never `discovery/` or an LLM SDK)
is mechanically true simply because neither of those two existing subsystems imports either.

**Alternatives considered**: Building a new synthetic-markup-mutation engine for "relabeled
controls" instead of reusing `InstitutionOverride` — rejected, duplicate machinery for a
solved problem. Making `slow_load` a literal `time.sleep()` injected by the eval harness
itself instead of the mock server's own existing fault — rejected; the mock server already
owns this concern and already has the enum value, so there's nothing left to build there.

## 7. Trajectory evaluation: offline mode and wasted-step scoring (EXT-5c)

**Decision**: `evals/trajectory.py --goal ... --runs N` drives the real `run_discovery()` loop
N times (FR-025's "drives a real discovery loop... rather than a simulated stand-in" is
satisfied by the loop, not by faking it away) but supports an `--offline` flag that swaps in a
small, deterministic, scripted fake `DiscoveryLLM` implementation (already structurally
possible — `DiscoveryLLM` is a `Protocol`, and tests elsewhere in this codebase already use fake
adapters/LLM clients the same way) instead of the real Gemini/Groq client, so CI can run this
command with zero API cost and zero network dependency, and the step-sequence-scoring code
itself (median/p90, stop-reason distribution, wasted-step counting) is unit-tested
deterministically against scripted trajectories. A real (online) run is still what produces the
actual baseline/comparison reports cited in any before/after claim — offline mode is for testing
the scorer, not for producing the measured numbers FR-027/FR-028 require.

Wasted-step counting implements the spec's resolved clarification directly: a step is wasted if
its `(action.kind, target signal)` matches the immediately preceding step's, or if
`post_observation.state_hash == observation.state_hash` for that step (no observable change) —
both values are already captured on every `DiscoveryDecision`, so no new instrumentation is
needed, only a comparison over the existing `DiscoveryRun.decisions` list.

**Baseline timing**: the baseline report (FR-027) is captured by running this command against
the pre-EXT-5a/EXT-5b codebase — i.e., before `harness/hooks.py` is wired into `loop.py` and
before `checkpoint.py` lands — and committed as a plain artifact under `evidence/evals/` before
either change merges, so the after-report (run post-merge, same goal/target, same N) is a true
comparison, not a retrospective guess.

**Rationale**: Matches the brief's explicit instructions (offline scripted mode for CI cost,
median/p90, stop-reason distribution, goal-reached rate, wasted steps, baseline-before-hooks
sequencing) and the spec's resolved "observation-diff based" wasted-step definition exactly.

**Alternatives considered**: Scoring trajectories from the structured evidence log after the
fact instead of from `DiscoveryRun.decisions` directly — rejected as an unnecessary parsing
layer; `decisions` already carries everything needed in typed form, and the log is redacted
prose, not a clean re-parse target. Treating "wasted" as model-self-reported — rejected per the
spec's own resolved answer (observation-diff, not self-report).

## 8. Parameter bindings CLI surface (EXT-3)

**Decision**: `cua replay`'s existing `--param key=value` (runtime values supplied *to* a
replay) is left completely unchanged. A **new**, separate surface is added on the
*discovery-save* side: `cua discover` (or a new `cua capabilities bind`-style step — exact
command name decided at task-breakdown time, not here) gains a repeatable `--bind
NAME=VALUE[:type]` option and a `--bindings-file path.yaml` option, both of which populate the
`input_parameters`/`parameter_bindings` arguments `distill()` already accepts today but which
`cli/main.py`'s `discover()` command currently always calls with `input_parameters=[]`. A bound
name flagged secret in the bindings file names an **environment variable**, never a literal
value — mirroring `replay/executor.py::_resolve_secret_parameters()`'s existing symbolic-
reference pattern exactly, so the same mental model applies on both the recording side and the
replay side.

**Rationale**: `distill(parameter_bindings=...)` already exists and is already tested
(`tests/unit/test_distill_secret_bindings.py`) — this is a CLI-plumbing gap, not a missing
capability, exactly as `discovery/distill.py`'s own docstring already documents ("a deliberate
design choice, not an unbuilt schema element... parameterizing requires an operator-supplied
binding"). `--bind`/`--bindings-file` is the operator-supplied-binding mechanism the docstring
was waiting on.

**Alternatives considered**: Inferring which typed values should become parameters
automatically (e.g., "anything that looks like an ID") — rejected; the existing design
deliberately leaves this to an explicit operator decision (the docstring is explicit that this
correlation "isn't inferred"), and automatic inference would second-guess that call.

## 9. MCP tool result shapes, secret rejection, and path safety (EXT-1)

**Decision**:
- `replay_workflow`'s output is a discriminated union mirroring `ReplayResult` plus two new
  members: `success | business_outcome | hard_failure | busy | needs_human` — never a bare MCP
  tool error for an expected-shape outcome (only a genuine programming-contract violation, e.g.
  malformed input, is a protocol-level tool error).
- Secret-flagged input parameters are rejected **before** `replay_capability()` is ever called:
  `tools.py` checks each supplied parameter name against `spec.input_parameters` and refuses
  (a typed error result, not a crash) if any supplied name maps to a `secret: true` parameter —
  the assistant is never even given the chance to pass a value through to the existing
  environment-resolution path, which is reserved for the CLI/local-operator path only for
  secret inputs (the assistant has none to offer, by construction).
- `get_run_report(run_id)` validates `run_id` against a strict allow-pattern
  (`^[a-z]+-[0-9a-f]{8}$`, matching the existing `f"discover-{uuid4().hex[:8]}"` /
  `f"replay-{uuid4().hex[:8]}"` generation scheme already used everywhere `run_id`s are minted)
  *and* confirms the resolved path (`evidence/runs/<run_id>/`) stays inside the configured
  `evidence/runs/` directory before any file is opened — tool input is untrusted by
  construction (an assistant could echo adversarial input from whatever it's connected to
  elsewhere), so this is a real boundary check, not decoration. It returns evidence *file
  references* (paths/URLs an operator or the console can open), never raw file bytes — keeping
  the console as the one place a human actually views a screenshot.
- A run blocked on a human decision (an open `intervention.json` for that `run_id`) maps to the
  typed `needs_human` result, carrying the run ID and the same `/interventions/{run_id}`
  console URL path the existing CLI already prints during a live run.

**Rationale**: Every one of these mirrors an existing, already-tested mechanism
(`ReplayResult`'s three shapes, `LeaseStore`/`InterventionRequest`, the existing `run_id`
minting scheme, the existing console route) — EXT-1 is wiring a new *entry point* onto
mechanisms that already exist and are already safe, not inventing new safety logic.

**Alternatives considered**: Letting `get_run_report` accept an arbitrary path or glob —
rejected outright; that's a path-traversal surface against untrusted tool input. Returning
screenshot bytes directly over the MCP transport — rejected; unnecessary payload size and
blurs the line the console already draws between "evidence reference" and "rendered to a
human."

## 10. Observability export mapping (EXT-6)

**Decision**: `cua[otel]` extra, off by default, enabled by a settings flag. One span per run,
one child span per step, one grandchild span per model call or action — using the OpenTelemetry
GenAI semantic conventions' existing attribute names for the model-call spans (model name,
token counts, latency) plus one custom, namespaced attribute for the per-call cost estimate
(no standard attribute for cost yet). Every span attribute passes through `redact()` before
being set, mirroring `EvidenceWriter`'s own "redact before write" pattern exactly. Exported via
the standard OTLP exporter, which Langfuse (and most other mainstream tools) already ingest
natively — one exporter, not a tool-specific one.

**Rationale**: Satisfies FR-040/FR-041/FR-042 with the smallest possible surface: reuse the
standard semantic convention where one exists, reuse the existing redactor unconditionally, and
change nothing about the local `log.jsonl` (it is written exactly as before; export is a side
channel, never a replacement, per FR-041).

**Alternatives considered**: A Langfuse-specific SDK integration — rejected; OTLP already
covers it and keeps this feature tool-agnostic, consistent with "widely supported trace format"
in the spec's own Assumptions.
