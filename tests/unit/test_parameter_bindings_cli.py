"""Unit tests for the `cua discover --bind`/`--bindings-file` CLI surface (spec EXT-3,
data-model.md "EXT-3 — Parameter bindings"): `--bind NAME=VALUE[:type]` and
`--bindings-file` YAML parse into `ParameterBinding`s; a secret binding whose value is not a
valid environment-variable name is rejected; a secret binding's value — an environment
variable NAME, never a literal — is what ends up in `parameter_bindings`, never a secret
literal (by construction: a CLI token/YAML file can only ever carry what the operator typed
there, and this module never asks for or accepts the literal for a secret field). No
network, no model access, no real browser."""

from __future__ import annotations

from pathlib import Path

import pytest
import typer

from cua.cli.main import (
    ParameterBinding,
    _load_bindings_file,
    _parse_bind_token,
    _resolve_bindings,
)


def test_parse_bind_token_defaults_to_string_type_and_non_secret() -> None:
    binding = _parse_bind_token("member_id=12345")

    assert binding == ParameterBinding(name="member_id", value="12345", type="string", secret=False)


def test_parse_bind_token_with_explicit_type() -> None:
    binding = _parse_bind_token("member_id=12345:int")

    assert binding.type == "int"
    assert binding.value == "12345"


def test_parse_bind_token_with_secret_marker_and_env_var_name() -> None:
    binding = _parse_bind_token("pin=PIN_ENV_VAR:string:secret")

    assert binding.secret is True
    assert binding.value == "PIN_ENV_VAR"


def test_parse_bind_token_missing_equals_is_rejected() -> None:
    with pytest.raises(typer.Exit):
        _parse_bind_token("not-a-binding")


def test_parse_bind_token_secret_with_non_env_var_shaped_value_is_rejected() -> None:
    with pytest.raises(typer.Exit):
        _parse_bind_token("pin=literal-secret-value:string:secret")


def test_parse_bind_token_secret_value_with_leading_digit_is_rejected() -> None:
    # Not a valid environment-variable name (must start with a letter or underscore) — this
    # is the actual guard against a value that merely *looks* like a plausible env var name
    # but isn't a legal one.
    with pytest.raises(typer.Exit):
        _parse_bind_token("pin=123_NOT_A_VALID_NAME:string:secret")


def test_load_bindings_file_parses_a_yaml_list(tmp_path: Path) -> None:
    path = tmp_path / "bindings.yaml"
    path.write_text(
        "- name: member_id\n"
        "  value: '12345'\n"
        "  type: int\n"
        "- name: pin\n"
        "  value: PIN_ENV_VAR\n"
        "  type: string\n"
        "  secret: true\n",
        encoding="utf-8",
    )

    bindings = _load_bindings_file(path)

    assert bindings == [
        ParameterBinding(name="member_id", value="12345", type="int", secret=False),
        ParameterBinding(name="pin", value="PIN_ENV_VAR", type="string", secret=True),
    ]


def test_load_bindings_file_rejects_a_non_list_yaml_document(tmp_path: Path) -> None:
    path = tmp_path / "bindings.yaml"
    path.write_text("name: member_id\nvalue: '12345'\n", encoding="utf-8")

    with pytest.raises(typer.Exit):
        _load_bindings_file(path)


def test_resolve_bindings_merges_bind_tokens_and_bindings_file(tmp_path: Path) -> None:
    path = tmp_path / "bindings.yaml"
    path.write_text(
        "- name: pin\n  value: PIN_ENV_VAR\n  type: string\n  secret: true\n",
        encoding="utf-8",
    )

    input_parameters, parameter_bindings = _resolve_bindings(["member_id=12345:int"], path)

    by_name = {p.name: p for p in input_parameters}
    assert by_name["member_id"].type == "int"
    assert by_name["member_id"].secret is False
    assert by_name["member_id"].required is True
    assert by_name["pin"].secret is True

    # The secret binding's VALUE is the environment-variable NAME — never a literal — the
    # only thing this CLI surface ever carries for a secret field.
    assert parameter_bindings == {"member_id": "12345", "pin": "PIN_ENV_VAR"}


def test_resolve_bindings_with_no_bindings_returns_empty() -> None:
    input_parameters, parameter_bindings = _resolve_bindings([], None)

    assert input_parameters == []
    assert parameter_bindings == {}
