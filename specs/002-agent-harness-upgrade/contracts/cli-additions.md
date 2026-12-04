# Contract: CLI Additions and Changes

Every existing `cua` command, flag, exit code, and output shape is unchanged (spec Assumptions:
"no existing CLI command... is removed or changed in a way that breaks it"). This contract
covers only what's new.

## `cua mcp-serve` (EXT-1)

```text
cua mcp-serve
```

No options beyond what `--help` needs. Launches the `FastMCP` stdio server and blocks until the
client (Claude Desktop/Claude Code) closes the connection. Same local trust boundary as every
other `cua` command (no login/token). Documented in `README.md` with the exact Claude Desktop
JSON config block and the `claude mcp add` command.

## `cua discover --resume RUN_ID` (EXT-5b)

```text
cua discover --resume RUN_ID
```

Mutually exclusive with `--goal`/`--target-url`/`--name` (those come from the checkpoint).
Loads `evidence/runs/RUN_ID/checkpoint.json`, relaunches a browser, re-observes, and either
resumes (checkpoint's live-state hash matches) or raises a human-decision request and exits
pointing at the operator console (checkpoint's live-state hash does not match) — never guesses
and proceeds. Exit codes unchanged in spirit: `0` on eventual `goal_reached`, `1` otherwise,
matching the existing `discover` command's codes.

## `cua discover --bind NAME=VALUE[:type]` / `--bindings-file PATH` (EXT-3)

```text
cua discover --goal "..." --target-url "..." --bind member_id=12345:string
cua discover --goal "..." --target-url "..." --bindings-file bindings.yaml
```

`--bind` is repeatable, following the existing `--param key=value` convention's shape (`cua
replay`'s flag) but applied at *save* time, not replay time. `--bindings-file` accepts a YAML
list of `{name, value, type, secret}` objects (data-model.md's `ParameterBinding`) for cases
with more than a couple of bindings or a secret binding (a secret's `value` is an **environment
variable name**, never a literal — identical convention to `replay/executor.py`'s existing
secret-parameter resolution). Exactly one of `--bind`/`--bindings-file` may be used per
invocation combined freely, or neither (today's unparameterized behavior, unchanged).

**Validation**: a `--bind`/`--bindings-file` entry whose literal value never actually appears
as a typed value anywhere in the run's recorded decisions is a CLI-level error at save time
(nothing to parameterize), not a silently-ignored no-op.

## `cua eval reliability` (EXT-4)

```text
cua eval reliability \
  --workflow lookup-member-balance --workflow another-workflow \
  --variation variant_b --variation validation_error \
  --repeats 3 --threshold 0.9 \
  --out evidence/evals/
```

Replays the named approved workflows against the cross-product of named variations
(`--variation` tokens map to `UIVariation`s per research.md §6 — an institution override name,
a `FaultKind` name, or `institution:fault` combined), repeated `--repeats` times each. Writes a
`ReliabilityReport` as both JSON and Markdown under `--out`. Exit code `0` if
`overall_success_rate >= threshold`, non-zero otherwise (FR-038) — this command is designed to
be usable as a CI gate, though wiring it into any specific CI workflow is left as an open
decision at implementation time (per the user's brief).

## `cua eval trajectory` (EXT-5c)

```text
cua eval trajectory --goal "..." --target-url "..." --runs 10 [--offline]
```

Runs real `run_discovery()` N (`--runs`) times for the same goal/target, producing a
`TrajectoryReport` (JSON + Markdown) under `evidence/evals/`. `--offline` substitutes a
scripted fake `DiscoveryLLM` for CI-cost-free, deterministic scorer testing; omitted (the
default) drives the real configured provider chain, which is what's required to produce any
report cited as a baseline or comparison (FR-027/FR-028).

## `pytest -m eval` marker

The `eval` pytest marker (new) is excluded from the default test run (`pytest` alone), since
`cua eval reliability`/`cua eval trajectory`-backed tests are deliberately slower and, in
non-`--offline` trajectory mode, cost real model calls. `pytest -m eval` runs them explicitly.
