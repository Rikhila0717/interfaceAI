"""Off-by-default, redacted OTLP trace export (spec EXT-6, FR-040-042; research.md §10;
data-model.md "EXT-6 — Trace export"). One span per run, one child span per step, one
grandchild span per model call — using the OpenTelemetry GenAI semantic conventions'
attribute names for model-call spans (still under `_incubating`, OTel's own not-yet-stable
namespace, but the only shipped source of these names) plus one custom, namespaced attribute
for the per-call cost estimate (no standard attribute for cost yet). Every attribute passes
through the same `redact()` function every other evidence write already uses — no exemption
(FR-042).

`opentelemetry` itself (the `cua[otel]` optional extra) is imported lazily, only when
`TraceExportSettings.enabled` is `True` — importing this module, or constructing a disabled
`TraceExporter`, never requires the extra to be installed at all (FR-040: off by default).
A passive, ADDITIONAL subscriber — this module never writes to `log.jsonl` and has no
coupling to `EvidenceWriter` at all, so enabling or disabling it changes nothing about what
the existing structured log already records (FR-041). Wiring a `TraceExporter`'s span
context managers around a real discovery/replay run is left to the caller (`cua discover`/
`cua replay`) as a natural extension point beyond this P3/optional story's own scope —
spec.md US8's Independent Test exercises this module's own behavior directly."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from cua.evidence.redact import redact

if TYPE_CHECKING:
    from opentelemetry.sdk.trace.export import SpanExporter
    from opentelemetry.trace import Tracer

_SERVICE_NAME = "cua"
_COST_ATTRIBUTE = "cua.cost.estimated_usd"
_RUN_ID_ATTRIBUTE = "cua.run_id"
_STEP_INDEX_ATTRIBUTE = "cua.step_index"
_LATENCY_ATTRIBUTE = "cua.latency_ms"


class TraceExportSettings(BaseModel):
    """data-model.md EXT-6. `enabled=False` (FR-040) is the only state that needs zero
    `opentelemetry` imports to construct or use `TraceExporter`."""

    model_config = ConfigDict(frozen=True)

    enabled: bool = False
    otlp_endpoint: str | None = None


class ModelCallSpanAttributes(BaseModel):
    """data-model.md EXT-6. `estimated_cost_usd` has no standard GenAI semconv attribute
    (yet), so it is exported under one namespaced custom key instead of an invented
    "standard" one."""

    model_config = ConfigDict(frozen=True)

    model: str
    provider: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float
    estimated_cost_usd: float | None = None


def _redact_attributes(attributes: dict[str, Any]) -> dict[str, Any]:
    """Every attribute value passes through `redact()` before being set (FR-042) — the same
    choke point every other evidence write already uses, not a second rule set. Non-string
    values (ints, floats, bools) pass through `redact()` unchanged, exactly as they do
    everywhere else it's called."""
    return {key: redact(value) for key, value in attributes.items()}


def _build_tracer(settings: TraceExportSettings, span_exporter: SpanExporter | None) -> Tracer:
    """Imports `opentelemetry` for the first time — only ever reached when
    `settings.enabled` is `True` (see `TraceExporter.__init__`). `span_exporter`, if given
    (tests only), is wrapped in a synchronous `SimpleSpanProcessor` so assertions can inspect
    exported spans immediately; the real default (an OTLP exporter) uses a batching
    processor, the standard production shape."""
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": _SERVICE_NAME}))
    if span_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    else:
        real_exporter = (
            OTLPSpanExporter(endpoint=settings.otlp_endpoint)
            if settings.otlp_endpoint
            else OTLPSpanExporter()
        )
        provider.add_span_processor(BatchSpanProcessor(real_exporter))
    return provider.get_tracer(_SERVICE_NAME)


class TraceExporter:
    """Owns one `Tracer` (built lazily, only if `settings.enabled`) and exposes one context
    manager per span level — run, step, model call — each nestable to get the
    run → step → model-call parent/child structure FR-040 asks for. Every method is a safe
    no-op when disabled: no `opentelemetry` import, no span, no network call."""

    def __init__(
        self, settings: TraceExportSettings, *, span_exporter: SpanExporter | None = None
    ) -> None:
        self._settings = settings
        self._tracer: Tracer | None = (
            _build_tracer(settings, span_exporter) if settings.enabled else None
        )

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    @contextmanager
    def run_span(self, run_id: str) -> Iterator[None]:
        if self._tracer is None:
            yield
            return
        with self._tracer.start_as_current_span(
            "cua.run", attributes=_redact_attributes({_RUN_ID_ATTRIBUTE: run_id})
        ):
            yield

    @contextmanager
    def step_span(self, run_id: str, step_index: int) -> Iterator[None]:
        if self._tracer is None:
            yield
            return
        with self._tracer.start_as_current_span(
            "cua.step",
            attributes=_redact_attributes(
                {_RUN_ID_ATTRIBUTE: run_id, _STEP_INDEX_ATTRIBUTE: step_index}
            ),
        ):
            yield

    @contextmanager
    def model_call_span(self, attrs: ModelCallSpanAttributes) -> Iterator[None]:
        if self._tracer is None:
            yield
            return
        from opentelemetry.semconv._incubating.attributes import gen_ai_attributes as genai

        span_attributes: dict[str, Any] = {
            genai.GEN_AI_REQUEST_MODEL: attrs.model,
            genai.GEN_AI_RESPONSE_MODEL: attrs.model,
            genai.GEN_AI_SYSTEM: attrs.provider,
            _LATENCY_ATTRIBUTE: attrs.latency_ms,
        }
        if attrs.input_tokens is not None:
            span_attributes[genai.GEN_AI_USAGE_INPUT_TOKENS] = attrs.input_tokens
        if attrs.output_tokens is not None:
            span_attributes[genai.GEN_AI_USAGE_OUTPUT_TOKENS] = attrs.output_tokens
        if attrs.estimated_cost_usd is not None:
            span_attributes[_COST_ATTRIBUTE] = attrs.estimated_cost_usd
        with self._tracer.start_as_current_span(
            "cua.model_call", attributes=_redact_attributes(span_attributes)
        ):
            yield


__all__ = ["TraceExportSettings", "ModelCallSpanAttributes", "TraceExporter"]
