"""Guards Constitution Principle II (v1.2.0): the replay execution path must have no import
path — direct or transitive — to `discovery/` or any LLM provider SDK, not just one hardcoded
name. Static and AST-based: it walks `import`/`from ... import` statements without executing
any code, so it also catches an import that would only fire at runtime inside a function
body, not just module-level imports."""

from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
# Every currently-forbidden provider-SDK module prefix, not one hardcoded name — `groq` was
# added alongside `discovery/groq_client.py` (beyond-assignment-scope LLM-provider-fallback
# addition, see research.md "LLM provider fallback"), the second SDK `discovery/` imports.
FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "google.genai",
    "google_genai",
    "groq",
    "cua.discovery",
)


def _cua_module_files(dotted: str) -> list[Path]:
    """All .py files backing a dotted `cua.*` module or package name."""
    base = SRC_ROOT.joinpath(*dotted.split("."))
    if base.is_dir():
        return sorted(base.rglob("*.py"))
    file = base.with_suffix(".py")
    return [file] if file.is_file() else []


def _resolve_relative(file: Path, module: str | None, level: int) -> str:
    """Resolve a `from . import x` / `from ..y import z` style import to a dotted `cua.*`
    name, relative to the package `file` lives in."""
    package_parts = list(file.relative_to(SRC_ROOT).with_suffix("").parts)
    if file.name == "__init__.py":
        package_parts = package_parts[:-1]
    else:
        package_parts = package_parts[:-1]
    base_parts = package_parts[: len(package_parts) - (level - 1)] if level > 1 else package_parts
    if module:
        return ".".join([*base_parts, module])
    return ".".join(base_parts)


def _direct_imports(file: Path) -> set[str]:
    tree = ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module is not None:
                names.add(node.module)
            elif node.level > 0:
                names.add(_resolve_relative(file, node.module, node.level))
    return names


def _transitive_first_party_imports(entry_module: str) -> set[str]:
    visited: set[str] = set()
    all_imports: set[str] = set()
    queue = [entry_module]
    while queue:
        module = queue.pop()
        if module in visited:
            continue
        visited.add(module)
        for file in _cua_module_files(module):
            for imported in _direct_imports(file):
                all_imports.add(imported)
                if imported == "cua" or imported.startswith("cua."):
                    queue.append(imported)
    return all_imports


def _violations(imports: set[str]) -> list[str]:
    return [
        name
        for name in imports
        if any(name == prefix or name.startswith(prefix + ".") for prefix in FORBIDDEN_PREFIXES)
    ]


def test_replay_package_exists_and_is_scanned() -> None:
    """Sanity check for the scanner itself: if `replay/` stops resolving to real files (a
    rename, a broken path), this test must fail loudly rather than silently scanning
    nothing and reporting a false "no violations"."""
    assert _cua_module_files("cua.replay"), "cua.replay resolved to no files — scanner is broken"


def test_replay_never_imports_discovery_or_llm_client() -> None:
    imports = _transitive_first_party_imports("cua.replay")
    violations = _violations(imports)
    assert not violations, (
        "replay/ must never import discovery/ or the google-genai client, directly or "
        f"transitively (Constitution Principle II). Found forbidden import(s): {violations}"
    )


def test_mcp_server_package_exists_and_is_scanned() -> None:
    """Sanity check for the scanner itself, mirroring
    `test_replay_package_exists_and_is_scanned` above — `cua.mcp_server` (spec EXT-1) is a
    second, independent entry point into the deterministic replay path (an assistant-
    triggered `replay_workflow`/`get_run_report` call), so it needs the identical guarantee:
    no path to `discovery/` or any LLM provider SDK, not just `replay/` itself."""
    assert _cua_module_files("cua.mcp_server"), (
        "cua.mcp_server resolved to no files — scanner is broken"
    )


def test_mcp_server_never_imports_discovery_or_llm_client() -> None:
    imports = _transitive_first_party_imports("cua.mcp_server")
    violations = _violations(imports)
    assert not violations, (
        "mcp_server/ must never import discovery/ or any LLM provider SDK, directly or "
        f"transitively (Constitution Principle II; spec EXT-1). Found forbidden import(s): "
        f"{violations}"
    )


def test_scanner_actually_detects_a_forbidden_import() -> None:
    """Proves the detector itself works — not just that today's `replay/` happens to be
    clean. Exercises `_violations` directly against a synthetic import set so this test
    needs no network/model access and doesn't require ever writing a poison file to disk."""
    assert _violations({"cua.discovery.llm_client"}) == ["cua.discovery.llm_client"]
    assert _violations({"google.genai.client"}) == ["google.genai.client"]
    assert _violations({"groq"}) == ["groq"]
    assert _violations({"groq.types.chat"}) == ["groq.types.chat"]
    assert _violations({"cua.policy.engine", "cua.surface.protocol"}) == []
