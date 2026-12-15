"""MODULE 7 - Demo 7: trace the Module 4 AGENT (the MAF credit-memo workflow) with OpenTelemetry.

Demos 7.5 and 7.6 traced the RAG assistant, which calls Azure through our gateway. The MAF agents of Module 4
call Azure directly, so until now they only showed up in a token counter (UsageMeter). Microsoft Agent Framework
has OpenTelemetry built in (agent_framework.observability): switch it on and every workflow, executor, agent run,
tool call and model call becomes a span with the standard GenAI attribute names (gen_ai.usage.input_tokens ...).

What this demo does:
  1. Sets up OpenTelemetry once: a local span file (runs/otel/spans.jsonl, always), OTLP if
     OTEL_EXPORTER_OTLP_ENDPOINT is set (Jaeger, an OTel Collector), Langfuse if LANGFUSE_PUBLIC_KEY and
     LANGFUSE_SECRET_KEY are set (Langfuse ingests OTLP at <base>/api/public/otel), Application Insights if
     APPLICATIONINSIGHTS_CONNECTION_STRING is set
  2. Tags EVERY span with user, team and use case (a span processor), so cost can be split per team later
  3. Runs the Demo 4.7 workflow once (research -> analyst -> writer -> reviewer -> approval -> finalise), with
     --auto-approve so it runs unattended; 4-6 model calls
  4. Prints the span tree with timings and tokens, and the token totals per agent

Prompt and answer TEXT is not recorded (MAF's sensitive-data switch stays off). Turn it on only with your
privacy team's agreement: ENABLE_SENSITIVE_DATA=true.

Run:  python m7_ops/demo7_trace_maf_agent.py
      python m7_ops/demo7_trace_maf_agent.py --company "Nirmaan Highways" --use-case early-warning-review
      python m7_ops/demo7_trace_maf_agent.py --show <trace_id>       (print a saved trace again, no model calls)
"""
import argparse
import asyncio
import base64
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.trace import Status, StatusCode

from common.config import get_settings
from common.otel import SPANS_FILE, JsonlSpanExporter, azure_monitor_exporter, read_spans

p = argparse.ArgumentParser()
p.add_argument("--company", default="Aranya Steel & Power")
p.add_argument("--use-case", default="credit-memo", help="tag for cost attribution (use case 1: credit-memo)")
p.add_argument("--show", metavar="TRACE_ID", help="only print a saved trace from runs/otel/spans.jsonl")
args = p.parse_args()
S = get_settings()
TAGS = {"app.team": S.team, "app.user": S.user, "app.use_case": args.use_case}


# ------------------------------------------------------------------ 1. OpenTelemetry set-up
class TagEverySpan(SpanProcessor):
    """Adds team, user and use case to every span when it starts (MAF's spans too), so any span can be grouped."""

    def on_start(self, span, parent_context=None):
        for k, v in TAGS.items():
            span.set_attribute(k, v)

    def on_end(self, span):
        pass


def langfuse_exporter():
    """Langfuse accepts OTLP/HTTP at <base>/api/public/otel, with the project keys as Basic auth."""
    from common.langfuse_setup import check_server, server_settings
    pk, sk, base = server_settings()
    if not (pk and sk):
        return None, "Langfuse: no LANGFUSE_* keys in .env (local span file only)"
    problem = check_server(base, pk, sk)
    if problem:
        return None, f"Langfuse: keys set but {problem}"
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    auth = base64.b64encode(f"{pk}:{sk}".encode()).decode()
    return (OTLPSpanExporter(endpoint=f"{base}/api/public/otel/v1/traces", headers={"Authorization": f"Basic {auth}"}),
            f"Langfuse at {base} (open Tracing; filter by user or tag)")


def setup() -> tuple[TracerProvider, list[str]]:
    provider = TracerProvider(resource=Resource.create({
        "service.name": "crisil-credit-memo-agent", "service.version": "1.0.0",
        "deployment.environment": "training", **TAGS}))
    provider.add_span_processor(TagEverySpan())
    provider.add_span_processor(SimpleSpanProcessor(JsonlSpanExporter()))
    notes = [f"local file {SPANS_FILE.relative_to(S.root)}"]
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if endpoint and "<" not in endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
        notes.append(f"OTLP/HTTP to {endpoint}")
    lf, note = langfuse_exporter()
    if lf is not None:
        provider.add_span_processor(BatchSpanProcessor(lf))
    notes.append(note)
    azmon = azure_monitor_exporter()
    if azmon is not None:
        provider.add_span_processor(BatchSpanProcessor(azmon))
        notes.append("Azure Monitor Application Insights")
    trace.set_tracer_provider(provider)
    # MAF's own instrumentation: spans for workflow, executors, agents, tools and model calls.
    from agent_framework.observability import enable_instrumentation
    enable_instrumentation(enable_sensitive_data=os.getenv("ENABLE_SENSITIVE_DATA", "").lower() == "true")
    notes.append("Microsoft Agent Framework instrumentation (agent_framework.observability.enable_instrumentation)")
    return provider, notes


# ------------------------------------------------------------------ 2. printing a trace
SHOW = {"gen_ai.request.model": "model", "gen_ai.usage.input_tokens": "in", "gen_ai.usage.output_tokens": "out",
        "gen_ai.agent.name": "agent", "gen_ai.tool.name": "tool", "executor.id": "executor"}


def print_tree(trace_id: str) -> None:
    spans = read_spans(trace_id)
    if not spans:
        print(f"No spans for trace {trace_id} in {SPANS_FILE}")
        return
    ids = {s["span_id"] for s in spans}
    by_parent: dict = {}
    for s in spans:
        by_parent.setdefault(s["parent_id"] if s["parent_id"] in ids else None, []).append(s)
    print(f"\nTRACE {trace_id}  ({len(spans)} spans)   tags: " +
          ", ".join(f"{k}={v}" for k, v in spans[0]["attributes"].items() if k.startswith("app.")))

    def show(parent, depth):
        for s in sorted(by_parent.get(parent, []), key=lambda x: x["start"]):
            a = s["attributes"]
            extra = "  ".join(f"{label}={a[k]}" for k, label in SHOW.items() if k in a)
            flag = "" if s["status"] != "ERROR" else "  ERROR"
            print(f"   {'  ' * depth}{s['name'][:48]:<{50 - 2 * depth}}{s['ms']:>9.0f} ms  {extra}{flag}")
            show(s["span_id"], depth + 1)
    show(None, 0)

    per_agent: dict = {}
    for s in spans:
        a = s["attributes"]
        if "gen_ai.usage.input_tokens" in a and s["name"].startswith("chat"):
            # the agent is on an ancestor 'invoke_agent' span: walk up
            parent, agent = s["parent_id"], "?"
            by_id = {x["span_id"]: x for x in spans}
            while parent in by_id:
                if "gen_ai.agent.name" in by_id[parent]["attributes"]:
                    agent = by_id[parent]["attributes"]["gen_ai.agent.name"]
                    break
                parent = by_id[parent]["parent_id"]
            t = per_agent.setdefault(agent, [0, 0, 0])
            t[0] += 1
            t[1] += a.get("gen_ai.usage.input_tokens", 0) or 0
            t[2] += a.get("gen_ai.usage.output_tokens", 0) or 0
    if per_agent:
        import json
        prices = json.loads((S.root / "common" / "gateway_config.json").read_text(encoding="utf-8"))["prices_usd_per_1m_tokens"]
        pr = next((v for k, v in prices.items() if not k.startswith("_") and k in S.chat_deployment), prices["_fallback"])
        print(f"\n   {'agent (from spans)':24s} {'model calls':>11s} {'tokens in':>10s} {'tokens out':>10s} {'cost Rs':>8s}")
        total = 0.0
        for name, (n, i, o) in per_agent.items():
            cost = (i * pr["input"] + o * pr["output"]) / 1e6 * S.usd_to_inr
            total += cost
            print(f"   {name:24s} {n:>11d} {i:>10d} {o:>10d} {cost:>8.3f}")
        print(f"   {'TOTAL':24s} {'':>11s} {'':>10s} {'':>10s} {total:>8.3f}   (list prices from gateway_config.json)")


if args.show:
    print_tree(args.show)
    sys.exit(0)

# ------------------------------------------------------------------ 3. run the Demo 4.7 workflow inside one trace
print("\nSTEP 1 - OpenTelemetry switched on:")
provider, notes = setup()
for n in notes:
    print("   -", n)
print(f"   every span is tagged: {TAGS}")

import m4_agents.demo7_maf_approval_workflow as wf  # noqa: E402  (after the provider is set)

print(f"\nSTEP 2 - Run the Demo 4.7 workflow for {args.company} (unattended: --auto-approve).")
tracer = trace.get_tracer("crisil.course.m7")
meter = wf.UsageMeter()
wf.OUT.mkdir(parents=True, exist_ok=True)
run_args = argparse.Namespace(company=args.company, auto_approve=True, decision=None, comments="")


async def traced_run() -> str:
    with tracer.start_as_current_span("credit_memo.request") as root:
        # Langfuse reads these to fill the trace's user, session and tags; other backends keep them as attributes
        root.set_attribute("user.id", S.user)
        root.set_attribute("langfuse.user.id", S.user)
        root.set_attribute("langfuse.trace.name", "credit_memo.request")
        root.set_attribute("langfuse.trace.tags", [S.team, args.use_case, "maf"])
        root.set_attribute("langfuse.trace.metadata.team", S.team)
        root.set_attribute("app.company", args.company)
        await wf.start(run_args, meter)
        root.set_status(Status(StatusCode.OK))
        return f"{root.get_span_context().trace_id:032x}"

trace_id = asyncio.run(traced_run())
provider.force_flush()

print("\nSTEP 3 - The trace: one tree for the whole run (workflow > executors > agents > model calls and tools).")
print_tree(trace_id)
print("\n   UsageMeter (MAF middleware, Demo 4.7) for comparison:")
print(meter.report())
provider.shutdown()

print(f"\nPrint it again later without model calls:  python m7_ops/demo7_trace_maf_agent.py --show {trace_id}")
print("\nWhat to notice:")
print("  - The agent is no longer a black box: every step, agent run, tool call and model call has a span with")
print("    its duration and tokens. The span totals match the UsageMeter: both read the same usage numbers.")
print("  - The approval step shows as its own executor span; the time a person takes is not in this trace when")
print("    they answer later from another process (that resume is a second trace, joined by the run id).")
print("  - Every span carries app.team, app.user and app.use_case: group by them for cost per team (Lab 7).")
print("  - One switch (enable_instrumentation) and standard exporters: the same spans go to the local file, Jaeger,")
print("    Langfuse or Application Insights without changing the agent code.")
