"""OpenTelemetry setup: standard traces for the course code (Module 7).

OpenTelemetry (OTel) is the open standard for traces, metrics and logs. Instrument once, then send the
same spans to any backend: Jaeger, Grafana Tempo, Langfuse, Datadog, Azure Monitor (Application Insights), Google Cloud Trace.

    from common.otel import setup_tracing, tracer
    setup_tracing()                       # once, at start-up
    with tracer().start_as_current_span("rag.answer") as span:
        span.set_attribute("app.question_chars", 42)

Where spans go:
  always             runs/otel/spans.jsonl (one JSON span per line: open it, or read it with demo 5)
  OTEL_EXPORTER_OTLP_ENDPOINT set  also sent over OTLP/HTTP, e.g. http://localhost:4318 for Jaeger
                     (docker compose up jaeger, then open http://localhost:16686)
  APPLICATIONINSIGHTS_CONNECTION_STRING set  also sent to Azure Monitor Application Insights
                     (Azure portal > your Application Insights > Transaction search / Application map)

Model calls get spans automatically from the official GenAI instrumentation, with the standard GenAI
attribute names (gen_ai.request.model, gen_ai.usage.input_tokens, ...). Prompt and answer TEXT is not
recorded unless OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true: keep it off for client data.
"""
import json
import os
from functools import lru_cache

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter, SpanExportResult

from .config import get_settings

SPANS_FILE = get_settings().runs_dir / "otel" / "spans.jsonl"


class JsonlSpanExporter(SpanExporter):
    """Writes each finished span as one JSON line (a tiny local 'backend' for the classroom)."""

    def __init__(self, path=SPANS_FILE):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def export(self, spans: list[ReadableSpan]) -> SpanExportResult:
        with open(self.path, "a", encoding="utf-8") as f:
            for s in spans:
                f.write(json.dumps({
                    "trace_id": f"{s.context.trace_id:032x}", "span_id": f"{s.context.span_id:016x}",
                    "parent_id": f"{s.parent.span_id:016x}" if s.parent else None, "name": s.name,
                    "start": s.start_time, "end": s.end_time, "ms": round((s.end_time - s.start_time) / 1e6, 1),
                    "status": s.status.status_code.name, "attributes": dict(s.attributes or {}),
                }, default=str) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self):
        pass


def instrument_model_sdk() -> str:
    """Microsoft track: automatic spans for every Azure OpenAI call (the official OpenAI GenAI instrumentation).

    It patches chat.completions.create and embeddings.create, which is what the gateway calls. Structured
    output calls (chat.completions.parse, used by gw.parse) do not get an automatic span: our own spans cover them.
    """
    from opentelemetry.instrumentation.openai_v2 import OpenAIInstrumentor
    OpenAIInstrumentor().instrument()
    return "openai SDK instrumented (opentelemetry-instrumentation-openai-v2)"


def azure_monitor_exporter():
    """Application Insights, if a connection string is set (Azure portal > Application Insights > Overview)."""
    conn = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "").strip()
    if not conn or "<" in conn:
        return None
    from azure.monitor.opentelemetry.exporter import AzureMonitorTraceExporter
    return AzureMonitorTraceExporter(connection_string=conn)


@lru_cache(maxsize=1)
def setup_tracing(service_name: str = "crisil-genai-labs") -> list[str]:
    """Configure OTel once per process. Returns a list of what was switched on (for printing)."""
    s = get_settings()
    resource = Resource.create({"service.name": service_name, "service.version": "1.0.0",
                                "deployment.environment": "training", "app.team": s.team})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(JsonlSpanExporter()))
    notes = [f"local file {SPANS_FILE.relative_to(s.root)}"]
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if endpoint and "<" not in endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
        notes.append(f"OTLP/HTTP to {endpoint}")
    azmon = azure_monitor_exporter()
    if azmon is not None:
        provider.add_span_processor(BatchSpanProcessor(azmon))
        notes.append("Azure Monitor Application Insights")
    trace.set_tracer_provider(provider)
    notes.append(instrument_model_sdk())
    return notes


def tracer(name: str = "crisil.course"):
    return trace.get_tracer(name)


def flush():
    p = trace.get_tracer_provider()
    if hasattr(p, "force_flush"):
        p.force_flush()


def read_spans(trace_id: str | None = None) -> list[dict]:
    if not SPANS_FILE.exists():
        return []
    rows = [json.loads(x) for x in SPANS_FILE.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [r for r in rows if trace_id is None or r["trace_id"] == trace_id]
