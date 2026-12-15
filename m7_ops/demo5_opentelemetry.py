"""MODULE 7 - Demo 5: OpenTelemetry traces for the RAG assistant.

Demo 1 read our own trace file (runs/traces.jsonl). Real platforms use the open standard, OpenTelemetry,
so the same traces can go to whichever tool the bank runs (Jaeger, Grafana, Datadog, Langfuse, and the
cloud's own: Azure Monitor Application Insights / Google Cloud Trace).

What this demo does:
  1. Switch on OTel (common/otel.py): a local span file, plus OTLP and/or Application Insights if configured
  2. Answer two questions. We create the business spans (rag.request > rag.retrieve, rag.generate);
     the official GenAI instrumentation adds a span for every model call, with standard attribute names
  3. Print each trace as a tree, with time, model, tokens and our cost attribute

See it in a real tracing UI (optional, needs Docker):
  docker compose up -d jaeger                       (from this folder; or the docker run line in DEPLOY.md)
  put OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 in .env, run this demo, open http://localhost:16686
See it in Azure (optional, no Docker): create an Application Insights resource, put its connection string
in .env as APPLICATIONINSIGHTS_CONNECTION_STRING, run this demo, then open the resource > Transaction search
(spans arrive after 1-3 minutes; the Application map shows the API and the model calls)

Run:  python m7_ops/demo5_opentelemetry.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opentelemetry.trace import Status, StatusCode

from common.config import get_settings
from common.llm import get_gateway
from common.otel import flush, read_spans, setup_tracing, tracer
from common.rag import generate, get_index

S = get_settings()
QUESTIONS = [("What corporate guarantee has Aranya Steel given, and for which company?", "analyst"),
             ("What is Aranya Steel's rating from Moody's?", "analyst")]

print("\nOpenTelemetry switched on:")
for note in setup_tracing():
    print("   -", note)
T = tracer()
gw = get_gateway()
trace_ids = []

for question, role in QUESTIONS:
    with T.start_as_current_span("rag.request") as root:
        root.set_attribute("app.feature", "credit-qa")
        root.set_attribute("app.user_role", role)
        root.set_attribute("app.team", S.team)
        root.set_attribute("app.question_chars", len(question))      # the length, not the text: privacy
        with T.start_as_current_span("rag.retrieve") as sp:
            hits = get_index().search(question, k=6, mode="hybrid", role=role)
            sp.set_attribute("retrieval.mode", "hybrid")
            sp.set_attribute("retrieval.k", 6)
            sp.set_attribute("retrieval.sources", [h["source"] for h in hits])
        with T.start_as_current_span("rag.generate") as sp:
            out = generate(question, hits)
            sp.set_attribute("app.cost_usd", round(float(out.get("cost_usd") or 0.0), 6))
            sp.set_attribute("app.citations", len(out["citations"]))
        refused = "not found" in out["answer"].lower()
        root.set_attribute("app.refused", refused)
        root.set_status(Status(StatusCode.OK))
        trace_ids.append(f"{root.get_span_context().trace_id:032x}")
    print(f"\nQ: {question}\nA: {out['answer'][:160]}")
flush()

KEYS = {"gen_ai.request.model": "model", "gen_ai.usage.input_tokens": "in_tokens",
        "gen_ai.usage.output_tokens": "out_tokens", "retrieval.k": "k", "app.cost_usd": "cost_usd", "app.refused": "refused"}
for tid in trace_ids:
    spans = read_spans(tid)
    by_parent: dict = {}
    for s in spans:
        by_parent.setdefault(s["parent_id"], []).append(s)
    print(f"\nTRACE {tid}  ({len(spans)} spans)")

    def show(parent, depth):
        for s in sorted(by_parent.get(parent, []), key=lambda x: x["start"]):
            attrs = ", ".join(f"{label}={s['attributes'][k]}" for k, label in KEYS.items() if k in s["attributes"])
            print(f"   {'  ' * depth}{s['name']:<38}{s['ms']:>8.0f} ms  {attrs}")
            show(s["span_id"], depth + 1)
    show(None, 0)

print(f"\nAll spans: {Path('runs/otel/spans.jsonl')}  (one JSON object per line)")
print("\nWhat to notice:")
print("  - Model-call spans appeared on their own, nested under OUR spans: one trace per request, end to end.")
print("  - gen_ai.* names are a standard, so any OTel backend can chart tokens and latency per model.")
print("  - No prompt or answer text is in the spans unless you switch it on: decide that with your privacy team.")
print("  - Production: send OTLP to an OpenTelemetry Collector, which forwards to the bank's tools.")
