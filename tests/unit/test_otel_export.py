"""Unit tests for `observability/otel_export.py` (spec EXT-6, FR-040-042): export disabled
(the default) produces zero OTLP calls and an unchanged `log.jsonl`; every span attribute —
including a deliberately sensitive value — is passed through `redact()` before being set.
No network: an in-memory span exporter stands in for the real OTLP one."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from cua.evidence.redact import REDACTED, clear_registered_secrets, register_secret_value
from cua.evidence.writer import EvidenceWriter
from cua.observability.otel_export import (
    ModelCallSpanAttributes,
    TraceExporter,
    TraceExportSettings,
)

SECRET_MODEL_NAME = "sekrit-model-name-007"


@pytest.fixture(autouse=True)
def _clean_secret_registry() -> Iterator[None]:
    clear_registered_secrets()
    yield
    clear_registered_secrets()


def test_default_settings_are_disabled() -> None:
    assert TraceExportSettings().enabled is False


def test_disabled_exporter_builds_no_tracer_and_never_touches_opentelemetry() -> None:
    exporter = TraceExporter(TraceExportSettings(enabled=False))

    assert exporter.enabled is False
    with (
        exporter.run_span("r1"),
        exporter.step_span("r1", 0),
        exporter.model_call_span(ModelCallSpanAttributes(model="m", provider="p", latency_ms=1.0)),
    ):
        pass  # no exception, no span, no network call — a pure no-op.


def test_disabled_export_leaves_log_jsonl_unchanged(tmp_path: Path) -> None:
    # `EvidenceWriter` reconfigures the global structlog root logger on construction
    # (`evidence/logging.py::configure_logging`), so each writer's full lifetime —
    # construction through its log_event() call — must finish before the next one is
    # constructed, or the second reconfiguration silently redirects the first's writes too.
    evidence_disabled = EvidenceWriter(tmp_path / "disabled", run_id="r1")
    # Identical log events written with and without a (disabled) TraceExporter wrapped
    # around them — disabled export must be indistinguishable from no export at all.
    exporter = TraceExporter(TraceExportSettings(enabled=False))
    with exporter.run_span("r1"):
        evidence_disabled.log_event("discovery_started", goal="g")

    evidence_enabled_absent = EvidenceWriter(tmp_path / "enabled_absent", run_id="r1")
    evidence_enabled_absent.log_event("discovery_started", goal="g")

    log_a = (tmp_path / "disabled" / "runs" / "r1" / "log.jsonl").read_text(encoding="utf-8")
    log_b = (tmp_path / "enabled_absent" / "runs" / "r1" / "log.jsonl").read_text(encoding="utf-8")
    # Strip the one genuinely-different field (timestamp) before comparing.
    event_a = json.loads(log_a)
    event_b = json.loads(log_b)
    del event_a["timestamp"]
    del event_b["timestamp"]
    assert event_a == event_b


def _span_attrs(span: ReadableSpan) -> dict[str, object]:
    return dict(span.attributes or {})


def test_enabled_export_produces_nested_run_step_model_call_spans() -> None:
    in_memory = InMemorySpanExporter()
    exporter = TraceExporter(TraceExportSettings(enabled=True), span_exporter=in_memory)

    with exporter.run_span("r1"):
        with exporter.step_span("r1", 0):
            with exporter.model_call_span(
                ModelCallSpanAttributes(
                    model="gemini-flash-latest",
                    provider="gemini",
                    input_tokens=100,
                    output_tokens=20,
                    latency_ms=432.1,
                    estimated_cost_usd=0.0012,
                )
            ):
                pass

    spans = in_memory.get_finished_spans()
    assert len(spans) == 3
    by_name = {span.name: span for span in spans}
    assert set(by_name) == {"cua.run", "cua.step", "cua.model_call"}

    run_span = by_name["cua.run"]
    step_span = by_name["cua.step"]
    model_call_span = by_name["cua.model_call"]

    # Parent/child nesting: step is a child of run; model_call is a child of step.
    assert step_span.parent is not None
    assert step_span.parent.span_id == run_span.context.span_id
    assert model_call_span.parent is not None
    assert model_call_span.parent.span_id == step_span.context.span_id

    model_attrs = _span_attrs(model_call_span)
    assert model_attrs["gen_ai.request.model"] == "gemini-flash-latest"
    assert model_attrs["gen_ai.response.model"] == "gemini-flash-latest"
    assert model_attrs["gen_ai.system"] == "gemini"
    assert model_attrs["gen_ai.usage.input_tokens"] == 100
    assert model_attrs["gen_ai.usage.output_tokens"] == 20
    assert model_attrs["cua.latency_ms"] == 432.1
    assert model_attrs["cua.cost.estimated_usd"] == 0.0012

    run_attrs = _span_attrs(run_span)
    assert run_attrs["cua.run_id"] == "r1"
    step_attrs = _span_attrs(step_span)
    assert step_attrs["cua.run_id"] == "r1"
    assert step_attrs["cua.step_index"] == 0


def test_every_span_attribute_is_redacted_including_a_sensitive_model_name() -> None:
    register_secret_value(SECRET_MODEL_NAME)
    in_memory = InMemorySpanExporter()
    exporter = TraceExporter(TraceExportSettings(enabled=True), span_exporter=in_memory)

    with exporter.model_call_span(
        ModelCallSpanAttributes(model=SECRET_MODEL_NAME, provider="test", latency_ms=1.0)
    ):
        pass

    span = in_memory.get_finished_spans()[0]
    attrs = _span_attrs(span)
    assert attrs["gen_ai.request.model"] == REDACTED
    assert attrs["gen_ai.response.model"] == REDACTED
    assert SECRET_MODEL_NAME not in str(attrs)


def test_optional_otlp_endpoint_setting_round_trips() -> None:
    settings = TraceExportSettings(enabled=True, otlp_endpoint="http://localhost:4318/v1/traces")
    assert settings.otlp_endpoint == "http://localhost:4318/v1/traces"
